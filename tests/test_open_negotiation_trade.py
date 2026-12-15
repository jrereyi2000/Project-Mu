"""Open contract negotiations block trades/releases/retires (FATWINDOW week-2 block, M-4932 / M-4933).

A live Madden PersonaNegotiation left on the old team after a trade finishes on the week advance and sets
Player.TeamIndex back to the old team while the Roster lists stay moved. The reader exposes it, load_save stores it
in player_negotiations, the GM trade engine skips it, the league-office plan refuses it, and the save writer's
planTrade/planRelease/planRetire refuse it as the last guard.
"""
import math

import pytest

from engines import gm_trade_engine as ge
from engines import trade_value as tv
from pipeline import league_office as lo
from pipeline import load_save as ls
from engines.gm_direction import SLOTS

SEASON, WEEK = 2036, 4


# ------------------------------------------------------------------------------------------------ helpers ----
def fits():
    rows = [(g, o, math.exp(15 + 0.09 * (o - 75))) for g in ("QB", "WR", "CB", "EDGE", "OT") for o in range(65, 98)]
    draft = [(p, 78 - 4 * math.log(p), 13e6 * p ** -0.55 + 6e5) for p in range(1, 225)]
    return tv.build_fits(rows, [], draft)


FITS = fits()


def make_player(pid, tid, group, ovr, age=27, hit=2_000_000, end=2037):
    pos = {"EDGE": "LEDG", "OT": "LT", "IOL": "LG", "LB": "MIKE", "S": "FS", "RB": "HB"}.get(group, group)
    return {"id": pid, "team_id": tid, "pos": pos, "group": group, "ovr": ovr, "age": age, "dev": "Normal",
            "name": f"Player {pid}",
            "contract": {"contract_id": pid * 10, "end_season": end, "no_trade_clause": False, "cut_penalty": 0,
                         "years": {y: (hit, False) for y in range(SEASON, end + 1)}}}


def roster(tid, base, ovr=75):
    out, pid = {}, base
    for g, n in SLOTS.items():
        for k in range(n + 1):
            pid += 1
            out[pid] = make_player(pid, tid, g, ovr if k < n else ovr - 5)
    while len(out) < 50:
        pid += 1
        out[pid] = make_player(pid, tid, "LB", 55)
    return out


def books(extra=None, open_=None):
    players = {}
    players.update(roster(1, 100))
    players.update(roster(2, 200))
    for p in (extra or []):
        players[p["id"]] = p
    b = {"season": SEASON, "week": WEEK, "window": "IN_SEASON",
         "teams": {1: {"abbr": "AAA", "city": "Alpha", "name": "Ants"},
                   2: {"abbr": "BBB", "city": "Beta", "name": "Bees"}},
         "gm": {1: {"gm_id": 1, "gm_name": "Ann A", "aggressiveness": 0.6, "risk_appetite": 0.5, "pick_affinity": 1.0,
                    "youth_bias": 0.0, "position_bias": {}, "voice": "", "user_controlled": False,
                    "suggestions_on": True},
                2: {"gm_id": 2, "gm_name": "Bob B", "aggressiveness": 0.6, "risk_appetite": 0.5, "pick_affinity": 1.0,
                    "youth_bias": 0.0, "position_bias": {}, "voice": "", "user_controlled": False,
                    "suggestions_on": True}},
         "ts": {1: {"direction": "CONTEND", "needs": [{"group": "WR", "score": 10}], "surplus": [],
                    "urgent_need": None, "proj_wins": 11},
                2: {"direction": "REBUILD", "needs": [{"group": "CB", "score": 5}], "surplus": [],
                    "urgent_need": None, "proj_wins": 4}},
         "cap": {1: {"cap_space": 20_000_000, "derived": False}, 2: {"cap_space": 20_000_000, "derived": False}},
         "players": players, "injuries": {}, "acquired": set(),
         "picks": {(2037, r, t): t for r in range(1, 8) for t in (1, 2)},
         "open": open_ or [], "executed": 0, "decided": 0, "first_week": 1, "made_this_week": 0, "hashes": set()}
    return ge.finish_books(b)


def pl(pid, frm, to):
    return {"type": "PLAYER", "player_id": pid, "from": frm, "to": to}


def deal(assets, a=1, b=2):
    return {"a": a, "b": b, "assets": assets, "trigger": "NEED"}


STAR = 900


def star_books(extra=None, open_=None, **kw):
    starred = make_player(STAR, 2, "WR", 82, age=30, hit=5_000_000, end=2036)
    return books(extra=[starred] + (extra or []), open_=open_, **kw)


def _player(pgid, team, status="Signed", open_negotiation=None):
    sal = [100, 200, 300, 400, 0, 0, 0]
    bon = [50, 50, 50, 50, 0, 0, 0]
    return {"pgid": pgid, "first_name": "P", "last_name": f"L{pgid}", "position": "WR", "archetype": None,
            "status": status, "team_index": team, "age": 26, "years_pro": 3, "overall": 70,
            "confidence": 50, "ratings": {"Speed": 80, "Awareness": 70},
            "contract": {"length": 4, "current_year": 1, "salary_by_year": sal, "bonus_by_year": bon}
            if status == "Signed" else None,
            "injury": {"status": "Uninjured", "type": "Invalid_", "min_weeks": 0, "max_weeks": 0,
                       "injured_reserve": False},
            "traits": {}, "cap_salary": 250, "open_negotiation": open_negotiation}


def _plan(open_talk_team=0):
    talk = {"table_id": 5633, "row": 25, "status": "Active", "type": "MindsetConversation",
            "team_index": open_talk_team}
    snap = {"meta": {"reader_version": 12}, "franchise": {"league_id": 7},
            "season": {"calendar_year": 2099, "stage": "NFLSeason", "week_type": "RegularSeason",
                       "week_index": 4, "offseason_stage": None},
            "teams": [{"team_index": 0, "short_name": "CHI"}, {"team_index": 1, "short_name": "ARI"}],
            "players": [_player(1, 0, open_negotiation=talk), _player(2, 0), _player(3, 1)],
            "depth_charts": [], "draft_class": [],
            "league_settings": {"sliders": {"progression_by_age": {"table_id": 9, "row": 0, "values": {"int0": 5}}},
                                "league_setting": {"table_id": 4290, "row": 0}}}
    return lo.Plan(snap, "REGULAR_WEEK", 2099, 4, None, "seed", {0: 100, 1: 101},
                   {1001: 1, 1002: 2, 1003: 3})


# ------------------------------------------------------------------------------------------ pure tests ----
def test_tradeable_refuses_a_player_with_an_open_contract_negotiation():
    p = make_player(1, 1, "WR", 80)
    assert tv.tradeable(p, season=SEASON)[0] is True
    p["open_negotiation"] = {"team_index": 2, "team": "BBB"}
    assert tv.tradeable(p, season=SEASON) == (False, "open contract negotiation")


def test_engine_never_offers_a_flagged_player_but_still_finds_the_unflagged_one(monkeypatch):
    flagged = make_player(STAR, 2, "WR", 82, age=30, hit=5_000_000, end=2036)
    flagged["open_negotiation"] = {"team_index": 2, "team": "BBB"}
    clean = make_player(901, 2, "WR", 82, age=30, hit=5_000_000, end=2036)
    b = books(extra=[flagged, clean])
    v = ge.Valuer(b, FITS)
    assert not ge.free_player(b, STAR) and ge.free_player(b, 901)
    cands = ge.evaluate(ge.buy_deals(b, v, 1), b, v)
    assert cands and all(not any(x.get("player_id") == STAR for x in c["assets"]) for c in cands)
    assert any(any(x.get("player_id") == 901 for x in c["assets"]) for c in cands)
    chk = ge.check_legality(deal([pl(STAR, 2, 1), {"type": "PICK", "pick": (2037, 4, 1), "from": 1, "to": 2}]),
                            b, v)
    assert not chk["tradeable"]["ok"] and "open contract negotiation" in chk["tradeable"]["detail"]


def test_recheck_expires_an_open_proposal_with_a_flagged_player():
    flagged = make_player(STAR, 2, "WR", 82, age=30, hit=5_000_000, end=2036)
    flagged["open_negotiation"] = {"team_index": 2, "team": "BBB"}
    assets = [pl(STAR, 2, 1), {"type": "PICK", "pick": (2037, 4, 1), "from": 1, "to": 2}]
    b = star_books(extra=[flagged], open_=[{"id": 24, "status": "PROPOSED", "origin": "ENGINE", "team_a_id": 1,
                                            "team_b_id": 2, "trade_window": "IN_SEASON", "expires_week": 4,
                                            "assets": assets}])
    # star_books already adds STAR; replace it with the flagged copy (same id)
    b["players"][STAR] = flagged
    b = ge.finish_books(b)

    class Cur:
        def execute(self, q, a=None):
            pass
    out = ge.recheck_open(Cur(), b)
    assert out and out[0][0] == 24 and "open contract negotiation" in out[0][1]


def test_plan_refuses_trade_release_retire_and_engine_deal_for_a_flagged_player():
    plan = _plan()
    assert plan.trade_player(1, 1, lo.PRIORITY_ENGINE_TRADE, "trade #41", tag=("trade", 41)) is False
    assert "open contract negotiation" in plan.results[("trade", 41)][1]
    assert plan.release_player(1, lo.PRIORITY_STAGE, "roster legality") is False
    assert plan.retire_player(1, lo.PRIORITY_STAGE, "retire") is False
    # the unflagged player on the same team still moves
    assert plan.trade_player(2, 1, lo.PRIORITY_ENGINE_TRADE, "trade #42", tag=("trade", 42)) is True

    # an APPROVED engine deal with the flagged player is refused whole, not turned into a plan error
    plan2 = _plan()
    proposal = {"id": 41, "status": "APPROVED", "flags": ["talks:9", "auto_approved"], "refusals": 0,
                "trade_window": "IN_SEASON", "assets": [
                    {"type": "PLAYER", "player_id": 1001, "from": 100, "to": 101},
                    {"type": "PLAYER", "player_id": 1003, "from": 101, "to": 100}]}
    lo.step_engine_trades(plan2, [proposal])
    ok, reason = plan2.results[("trade", 41)]
    assert ok is False and "open contract negotiation" in reason
    assert plan2.db["engine_trades"][0]["id"] == 41
    assert plan2.trades == []


# ----------------------------------------------------------------------------------- real Postgres test ----
@pytest.mark.integration
def test_load_save_stores_and_engine_reads_open_negotiations(scratch_pg):
    """Real Postgres: load_save writes player_negotiations from the reader snapshot and the GM engine reads the
    flagged player back; a reload replaces the season's rows. Then the engine skips the flagged player and still
    offers the unflagged one."""
    cur = scratch_pg
    cur.execute("CREATE TABLE players (id INT PRIMARY KEY, player_name TEXT)")
    cur.execute("CREATE TABLE teams (id INT PRIMARY KEY, abbreviation TEXT)")
    cur.execute("""CREATE TABLE player_negotiations (
        player_id INT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
        season INT NOT NULL,
        team_id INT REFERENCES teams(id) ON DELETE SET NULL,
        team_index INT,
        status VARCHAR(16) NOT NULL DEFAULT 'Active',
        negotiation_type VARCHAR(48),
        observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (player_id, season))""")
    cur.execute("INSERT INTO players VALUES (1, 'Turner'), (2, 'Mitchell'), (3, 'Frenzy')")
    cur.execute("INSERT INTO teams VALUES (10, 'CIN')")
    snap = {"meta": {"reader_version": 12}, "players": [
        {"pgid": 23031, "open_negotiation": {"team_index": 1, "status": "Active", "type": "MindsetConversation"}},
        {"pgid": 14649, "open_negotiation": None},
        {"pgid": 13200, "open_negotiation": {"team_index": 7, "status": "Active", "type": "FreeAgentFrenzy"}}]}
    players = {23031: (1, 10, "CB", "Turner"), 14649: (2, 17, "WR", "Mitchell"),
               13200: (3, 32, "WR", "Frenzy")}
    report = {}
    # M-4949 F1: a FreeAgentFrenzy talk is not a contract negotiation and is not stored.
    assert ls.load_player_negotiations(cur, snap, 2026, {1: 10}, players, report) == 1
    assert ge.read_open_negotiations(cur, 2026) == {1: {"team_index": 1, "team": "CIN"}}
    # reader_version < 12 leaves the table alone
    old = {"meta": {"reader_version": 11}, "players": [{"pgid": 14649, "open_negotiation": None}]}
    assert ls.load_player_negotiations(cur, old, 2026, {1: 10}, players, {}) == 0
    assert ge.read_open_negotiations(cur, 2026) == {1: {"team_index": 1, "team": "CIN"}}
    # a later snapshot reload replaces the season's rows
    newer = {"meta": {"reader_version": 12}, "players": [{"pgid": 14649, "open_negotiation": None}]}
    assert ls.load_player_negotiations(cur, newer, 2026, {1: 10}, players, {}) == 0
    assert ge.read_open_negotiations(cur, 2026) == {}

    # Engine with the real read: flagged player cannot move, unflagged player is still offered.
    flag = make_player(STAR, 2, "WR", 82, age=30, hit=5_000_000, end=2036)
    flag["open_negotiation"] = {"team_index": 2, "team": "BBB"}
    clean = make_player(901, 2, "WR", 82, age=30, hit=5_000_000, end=2036)
    b = books(extra=[flag, clean])
    v = ge.Valuer(b, FITS)
    cands = ge.evaluate(ge.buy_deals(b, v, 1), b, v)
    assert cands and any(any(x.get("player_id") == 901 for x in c["assets"]) for c in cands)
    assert all(not any(x.get("player_id") == STAR for x in c["assets"]) for c in cands)
