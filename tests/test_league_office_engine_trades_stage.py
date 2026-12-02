"""`step_engine_trades` reads the league-office stage: an APPROVED offseason CPU deal must be planned at its own
stop, not turned into a plan error (audit-c1 F1, M-3306).

The office passed its stage **name** ("OFFSEASON_START", "RESIGN", …) into `gm_trade_engine.stale_reason`, which
compares it with the int in the deal's `stage:<n>` flag, so every APPROVED offseason deal raised
`TypeError: '<' not supported between instances of 'int' and 'str'`. `Plan.step` turns that into a plan error, so
`run()` rolled back and the stop lost its re-signings, FA wave, UDFA and cut-down writes.

Pure: a stand-in `Plan` and a deal dict, no database.
"""
from types import SimpleNamespace

import pytest

from engines import gm_trade_engine as ge
from pipeline import league_office as lo

# (league-office stop, the GM stage that stop closes out)
STOPS = [("OFFSEASON_START", 1), ("RESIGN", 2), ("FREE_AGENCY", 3), ("COMBINE", 3), ("PRO_DAY", 3),
         ("DRAFT", 4), ("UDFA", 4), ("CUTDOWN", 5), ("PRESEASON", 5)]


def deal(stage):
    return {"id": 1, "trade_window": "OFFSEASON", "status": "APPROVED", "season": 2026,
            "flags": ["talks:1", "auto_approved", f"stage:{stage}"], "assets": [], "refusals": 0}


def run_step(stop, proposals, week=None):
    """`plan.stage` is the office's stage name, exactly as `plan_stage` sets it; the week is the stop's own."""
    notes = []
    plan = SimpleNamespace(stage=stop, week=week if week is not None else lo.STAGE_WEEKS[stop],
                           db={"engine_trades": []},
                           note=lambda tag, ok, msg: notes.append((tag, ok, msg)),
                           pgid=lambda pid: None, team_index={}, claimed={})
    lo.step_engine_trades(plan, proposals)          # must not raise: Plan.step would make it a plan error
    return plan.db["engine_trades"], notes


@pytest.mark.parametrize("stop,stage", STOPS)
def test_a_deal_from_the_stops_own_stage_is_planned(stop, stage):
    """Its own stage: no expiry, and only the player legs are left to check (there are none here)."""
    records, notes = run_step(stop, [deal(stage)])
    assert records[0]["status"] is None and records[0]["reason"] is None
    assert notes[0][1] is True


@pytest.mark.parametrize("stop,stage", STOPS)
def test_a_deal_from_an_earlier_stage_is_expired(stop, stage):
    """One stage earlier: "offseason stage N is over" — the stop that closed it out never comes back for it."""
    if stage == 1:
        pytest.skip("stage 1 is the earliest: there is no earlier stage to expire a deal from")
    records, notes = run_step(stop, [deal(stage - 1)])
    assert records[0]["status"] == "EXPIRED"
    assert records[0]["reason"] == f"offseason stage {stage - 1} is over"
    assert notes[0][1] is False


def test_the_stage_map_is_the_one_the_hook_uses():
    """One map for both sides of M-3299: the office's stage name -> the GM stage, for every stop the office has."""
    assert {stop for stop, _ in STOPS} == set(ge.LEAGUE_STAGE_GM_STAGE)
    assert all(ge.LEAGUE_STAGE_GM_STAGE[stop] == stage for stop, stage in STOPS)
    assert {stop for stop, _ in STOPS} <= set(lo.STAGES)      # they are the office's own stage names


def test_an_in_season_write_is_unchanged():
    """In season no stage is passed at all: the deadline rule decides, as before."""
    rec = {"id": 2, "trade_window": "IN_SEASON", "status": "APPROVED", "flags": ["auto_approved"], "assets": []}
    records, _ = run_step("REGULAR_WEEK", [rec], week=5)      # week 5: trades are open
    assert records[0]["status"] is None
    records, _ = run_step("REGULAR_WEEK", [dict(rec)], week=14)   # past the deadline
    assert records[0]["status"] == "EXPIRED" and records[0]["reason"] == "trade deadline passed"


def test_a_draft_day_deal_expires_once_the_picks_are_past():
    """The same mapped stage drives stale_reason's DRAFT_DAY branch: a Round 1 pick is still live at UDFA (stage 4)
    and made by CUTDOWN (stage 5)."""
    live = {"id": 3, "trade_window": "DRAFT_DAY", "status": "APPROVED", "flags": ["auto_approved", "round:1"],
            "assets": [], "refusals": 0}
    records, _ = run_step("UDFA", [live])
    assert records[0]["status"] is None
    records, _ = run_step("CUTDOWN", [dict(live)])
    assert records[0]["status"] == "EXPIRED" and records[0]["reason"] == "the pick was made"


def test_stale_reason_never_sees_a_stage_name():
    """The bug itself, in one line: an int stage plans, a str stage raises."""
    p = {"trade_window": "OFFSEASON", "flags": ["stage:1"]}
    assert ge.stale_reason(p, 24, "OFFSEASON", 1) is None
    with pytest.raises(TypeError):
        ge.stale_reason(p, 24, "OFFSEASON", "OFFSEASON_START")


@pytest.mark.parametrize("stop,stage", STOPS)
def test_a_stored_deal_from_the_stops_own_stage_with_expires_week_is_planned(stop, stage):
    """M-3315 F1b: stored offseason deals carry expires_week = OFFSEASON_WEEK (24); stops 2-9 must still plan them."""
    p = {"id": 1, "trade_window": "OFFSEASON", "status": "APPROVED", "week": ge.OFFSEASON_WEEK,
         "expires_week": ge.OFFSEASON_WEEK, "flags": ["auto_approved", f"stage:{stage}"], "assets": [], "refusals": 0}
    records, _ = run_step(stop, [p])
    assert (records[0]["status"], records[0]["reason"]) == (None, None)


def test_a_stored_round_one_draft_day_deal_is_live_at_udfa_and_made_by_cutdown():
    p = {"id": 3, "trade_window": "DRAFT_DAY", "status": "APPROVED", "week": ge.OFFSEASON_WEEK,
         "expires_week": ge.OFFSEASON_WEEK, "flags": ["auto_approved", "round:1"], "assets": [], "refusals": 0}
    records, _ = run_step("UDFA", [dict(p)])
    assert records[0]["status"] is None
    records, _ = run_step("CUTDOWN", [dict(p)])
    assert records[0]["reason"] == "the pick was made"


def test_in_season_expiry_with_expires_week_is_unchanged():
    p = {"id": 2, "trade_window": "IN_SEASON", "status": "APPROVED", "week": 5, "expires_week": 5,
         "flags": ["auto_approved"], "assets": [], "refusals": 0}
    records, _ = run_step("REGULAR_WEEK", [p], week=6)
    assert records[0]["reason"] == "expired after week 5"
