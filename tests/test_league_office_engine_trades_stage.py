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


# ------------------------------------------------------------ F1 (M-5028): offseason roster limit ----
TEAM_IDS = {0: 100, 1: 101}


class RosterPlan:
    """A fake Plan with just what step_engine_trades reads: the roster view the writer counts, trade_player that
    updates it, and the snapshot team names."""

    def __init__(self, stage, view, ir=None, week=None, team_ids=None):
        self.stage = stage
        self.week = week if week is not None else lo.STAGE_WEEKS[stage]
        self.db = {"engine_trades": []}
        self.view = dict(view)
        self.ir = dict(ir or {})
        self.team_index = {tid: ti for ti, tid in (team_ids or TEAM_IDS).items()}
        self.snapshot = {"teams": [{"team_index": 0, "short_name": "T1"},
                                   {"team_index": 1, "short_name": "T2"}]}
        self.players = {g: {"first_name": "P", "last_name": str(g)} for g in view}
        self.claimed, self.results, self.trade_calls = {}, {}, []

    def pgid(self, player_id):
        return player_id

    def team_abbr(self, ti):
        return self.snapshot["teams"][ti]["short_name"]

    def roster_status(self, g):
        return self.view.get(g, (None, None))

    def on_ir(self, g):
        return bool(self.ir.get(g))

    def active_roster_count(self, ti):
        return sum(1 for g, (st, t) in self.view.items()
                   if t == ti and st in ("Signed", "Expiring") and not self.on_ir(g))

    def trade_player(self, g, to_index, priority, reason, tag=None, db_executed=False):
        if g in self.claimed:
            return False
        self.claimed[g] = ("trade", to_index, priority)
        st, _ = self.view[g]
        self.view[g] = (st, to_index)
        self.trade_calls.append((g, to_index))
        return True

    def name(self, g):
        return f"P{g}"

    def note(self, tag, ok, reason=""):
        if tag is not None:
            self.results[tag] = (ok, reason)
        return ok


def do_plan(plan, proposals):
    for p in proposals:
        for a in p.get("assets") or []:
            if a.get("type") != "PLAYER" or a["player_id"] in plan.view:
                continue
            fr = plan.team_index[a["from"]]
            plan.view[a["player_id"]] = ("Signed", fr)
            plan.players[a["player_id"]] = {"first_name": "P", "last_name": str(a["player_id"])}
    lo.step_engine_trades(plan, proposals)
    return [(t["id"], plan.results.get(("trade", t["id"]))) for t in plan.db["engine_trades"]]


def trade_deal(pid_, legs, stage=2):
    """legs: [(player_id, from_team_index, to_team_index)]."""
    return {"id": pid_, "trade_window": "OFFSEASON", "status": "APPROVED", "season": 2026,
            "week": ge.OFFSEASON_WEEK, "expires_week": ge.OFFSEASON_WEEK,
            "flags": ["auto_approved", f"stage:{stage}"], "refusals": 0,
            "assets": [{"type": "PLAYER", "player_id": g, "from": TEAM_IDS[fr], "to": TEAM_IDS[to]}
                       for g, fr, to in legs]}


def roster_at(team, n_signed, n_expiring):
    view, nxt = {}, 1
    for _ in range(n_signed):
        view[nxt] = ("Signed", team)
        nxt += 1
    for _ in range(n_expiring):
        view[nxt] = ("Expiring", team)
        nxt += 1
    return view, nxt


def test_offseason_engine_trades_count_expiring_cumulatively_in_id_order():
    """F1 (M-5028): T1 at 78 (73 Signed + 5 Expiring) takes +2 (to 80), then +1 is refused whole, a net-0 deal is
    written, and an IR player incoming does not count. On main deal B is written."""
    view, nxt = roster_at(0, 73, 5)
    for _ in range(10):
        view[nxt] = ("Signed", 1)
        nxt += 1
    deals = [
        trade_deal(1, [(500, 1, 0), (501, 1, 0)]),
        trade_deal(2, [(502, 1, 0)]),
        trade_deal(3, [(503, 1, 0), (1, 0, 1)]),
        trade_deal(4, [(504, 1, 0)]),
    ]
    plan = RosterPlan("RESIGN", view, ir={504: True})
    results = do_plan(plan, deals)
    by_id = dict(results)
    assert by_id[1][0] is True
    assert by_id[2][0] is False and "T1 81 > 80" in by_id[2][1]
    assert by_id[3][0] is True
    assert by_id[4][0] is True
    assert plan.active_roster_count(0) == 80
    assert (502, 0) not in plan.trade_calls                    # the refused deal planned no leg
    assert (504, 0) in plan.trade_calls


def test_offseason_refused_deal_plans_nothing_of_a_multi_leg_deal():
    view, nxt = roster_at(0, 74, 5)                            # 79 active
    view[nxt] = ("Signed", 1)
    plan = RosterPlan("RESIGN", view)
    results = do_plan(plan, [trade_deal(9, [(600, 1, 0), (601, 1, 0)])])
    assert results == [(9, (False, "roster limit: T1 81 > 80"))]
    assert plan.trade_calls == []
    assert plan.active_roster_count(0) == 79


def test_offseason_team_already_over_limit_may_take_a_deal_that_lowers_it():
    """The writer refuses only a rise above the ceiling (finalArs > wasArs && finalArs > ceiling)."""
    view, nxt = roster_at(0, 76, 5)                            # 81 active
    view[nxt] = ("Signed", 1)
    plan = RosterPlan("RESIGN", view)
    results = do_plan(plan, [trade_deal(10, [(1, 0, 1)])])
    assert results == [(10, (True, "trade #10"))]
    assert plan.active_roster_count(0) == 80
    # and a +1 to a team already over is refused
    plan2 = RosterPlan("RESIGN", dict(view))
    results2 = do_plan(plan2, [trade_deal(11, [(700, 1, 0)])])
    assert results2 == [(11, (False, "roster limit: T1 82 > 80"))]


def test_in_season_engine_trades_are_not_refused_here():
    """In season step_legality trims to MAX_ACTIVE after the trades, so this check is offseason-only."""
    view, nxt = roster_at(0, 73, 5)
    view[nxt] = ("Signed", 1)
    plan = RosterPlan("REGULAR_WEEK", view, week=5)
    p = {"id": 12, "trade_window": "IN_SEASON", "status": "APPROVED", "week": 5, "flags": ["auto_approved"],
         "refusals": 0,
         "assets": [{"type": "PLAYER", "player_id": 800 + i, "from": TEAM_IDS[1], "to": TEAM_IDS[0]}
                    for i in range(3)]}
    results = do_plan(plan, [p])
    assert results == [(12, (True, "trade #12"))]
    assert plan.active_roster_count(0) == 81
