"""GM trade proposal engine (docs/done/team_management/03_GM_AGENTS_PLAN.md Phase 4). Synthetic books: no database."""
import math
from decimal import Decimal

import pytest

from engines import gm_trade_engine as ge
from engines import trade_value as tv
from engines.gm_direction import SLOTS

SEASON, WEEK = 2036, 4


def fits():
    rows = [(g, o, math.exp(15 + 0.09 * (o - 75))) for g in ("QB", "WR", "CB", "EDGE", "OT") for o in range(65, 98)]
    draft = [(p, 78 - 4 * math.log(p), 13e6 * p ** -0.55 + 6e5) for p in range(1, 225)]
    return tv.build_fits(rows, [], draft)


FITS = fits()


def make_player(pid, tid, group, ovr, age=27, hit=2_000_000, end=2037, ntc=False, penalty=0):
    pos = {"EDGE": "LEDG", "OT": "LT", "IOL": "LG", "LB": "MIKE", "S": "FS", "RB": "HB"}.get(group, group)
    return {"id": pid, "team_id": tid, "pos": pos, "group": group, "ovr": ovr, "age": age, "dev": "Normal",
            "name": f"Player {pid}",
            "contract": {"contract_id": pid * 10, "end_season": end, "no_trade_clause": ntc, "cut_penalty": penalty,
                         "years": {y: (hit, False) for y in range(SEASON, end + 1)}}}


def roster(tid, base, ovr=75):
    """Starters at `ovr`, one backup per group 5 below, padded to 50 with low LBs."""
    out = {}
    pid = base
    for g, n in SLOTS.items():
        for k in range(n + 1):
            pid += 1
            out[pid] = make_player(pid, tid, g, ovr if k < n else ovr - 5)
    while len(out) < 50:
        pid += 1
        out[pid] = make_player(pid, tid, "LB", 55)
    return out


def books(direction_a="CONTEND", direction_b="REBUILD", cap_a=20_000_000, cap_b=20_000_000, week=WEEK, extra=None,
          open_=None, injuries=None, gm_a=None):
    players = {}
    players.update(roster(1, 100))
    players.update(roster(2, 200))
    for p in (extra or []):
        players[p["id"]] = p
    b = {"season": SEASON, "week": week, "window": "IN_SEASON",
         "teams": {1: {"abbr": "AAA", "city": "Alpha", "name": "Ants"}, 2: {"abbr": "BBB", "city": "Beta", "name": "Bees"}},
         "gm": {1: dict({"gm_id": 1, "gm_name": "Ann A", "aggressiveness": 0.6, "risk_appetite": 0.5,
                         "pick_affinity": 1.0, "youth_bias": 0.0, "position_bias": {}, "voice": "", "user_controlled": False,
                         "suggestions_on": True}, **(gm_a or {})),
                2: {"gm_id": 2, "gm_name": "Bob B", "aggressiveness": 0.6, "risk_appetite": 0.5, "pick_affinity": 1.0,
                    "youth_bias": 0.0, "position_bias": {}, "voice": "", "user_controlled": False,
                    "suggestions_on": True}},
         "ts": {1: {"direction": direction_a, "needs": [{"group": "WR", "score": 10}], "surplus": [], "urgent_need": None,
                    "proj_wins": 11},
                2: {"direction": direction_b, "needs": [{"group": "CB", "score": 5}], "surplus": [], "urgent_need": None,
                    "proj_wins": 4}},
         "cap": {1: {"cap_space": cap_a, "derived": False}, 2: {"cap_space": cap_b, "derived": False}},
         "players": players, "injuries": injuries or {}, "acquired": set(),
         "picks": {(2037, r, t): t for r in range(1, 8) for t in (1, 2)},
         "open": open_ or [], "executed": 0, "decided": 0, "first_week": 1, "made_this_week": 0, "hashes": set()}
    return ge.finish_books(b)


STAR = 900


def star_books(**kw):
    star = make_player(STAR, 2, "WR", 82, age=30, hit=5_000_000, end=2036)
    return books(extra=[star] + kw.pop("extra", []), **kw)


def deal(assets, a=1, b=2):
    return {"a": a, "b": b, "assets": assets, "trigger": "NEED"}


def pl(pid, frm, to):
    return {"type": "PLAYER", "player_id": pid, "from": frm, "to": to}


def pk(rd, orig, frm, to, season=2037):
    return {"type": "PICK", "pick": (season, rd, orig), "from": frm, "to": to}


def base_deal():
    return deal([pl(STAR, 2, 1), pk(4, 1, 1, 2)])      # an 82 OVR veteran on an expiring deal: a 4th (the ladder)


def test_legal_baseline():
    b = star_books()
    checks = ge.check_legality(base_deal(), b, ge.Valuer(b, FITS))
    assert ge.legal(checks), checks


def test_cap_fails():
    b = star_books(cap_a=3_000_000)
    assert not ge.check_legality(base_deal(), b)["cap"]["ok"]


def test_ntc_fails():
    b = star_books()
    b["players"][STAR]["contract"]["no_trade_clause"] = True
    assert not ge.check_legality(base_deal(), b)["ntc"]["ok"]


def test_roster_fails_over_max():
    b = star_books()
    while len(b["roster"][1]) < ge.ROSTER_MAX_IN_SEASON:
        pid = 5000 + len(b["roster"][1])
        b["players"][pid] = make_player(pid, 1, "LB", 60)
        b["roster"][1].append(pid)
    chk = ge.check_legality(base_deal(), b)["roster"]                   # at the max, taking one more: release first
    assert chk["ok"] and chk["release"] == {"AAA": b["players"][min(
        (pid for pid in b["roster"][1] if pid not in b["ctx"][1]["starter_ids"]
         and pid not in b["ctx"][1]["rotation_ids"] and b["players"][pid]["group"] not in ("QB", "K", "P")),
        key=lambda pid: (b["players"][pid]["ovr"], -b["players"][pid]["age"]))]["name"]}
    assert ge.steps_text(b, dict(base_deal(), legality={"roster": chk}))[0].startswith("The Alpha Ants are at the roster max")
    pid = 5999
    b["players"][pid] = make_player(pid, 1, "LB", 60)
    b["roster"][1].append(pid)                                            # one over already: one more is two over
    assert not ge.check_legality(base_deal(), b)["roster"]["ok"]
    # a team already over the max may still trade one-for-one
    swap = deal([pl(STAR, 2, 1), pl(b["roster"][1][-1], 1, 2)])
    assert ge.check_legality(swap, b)["roster"]["ok"]


def test_the_in_season_roster_limit_is_the_games_65():
    """P8-16 F2: 53 was not the game's limit. transactions_engine.ROSTER_LIMIT (the number the roster API reports
    and signings use) is 65, and a franchise carrying 65 active players was refused every net-incoming package.
    The offseason ceiling is the same mod's other number, 80 (M-3307: pre-80, cut-65)."""
    from engines.transactions_engine import OFFSEASON_ROSTER_LIMIT, ROSTER_LIMIT
    assert ge.ROSTER_MAX_IN_SEASON == ROSTER_LIMIT == 65
    assert ge.ROSTER_MAX_OFFSEASON == OFFSEASON_ROSTER_LIMIT == 80
    b = star_books()
    while len(b["roster"][1]) < 65:
        pid = 5000 + len(b["roster"][1])
        b["players"][pid] = make_player(pid, 1, "LB", 60)
        b["roster"][1].append(pid)
    chk = ge.check_legality(base_deal(), b)["roster"]          # 65 active + one in: he releases a depth player first
    assert chk["ok"] and chk["release"].get("AAA")
    b["players"][5999] = make_player(5999, 1, "LB", 60)
    b["roster"][1].append(5999)                                # 66 active is genuinely over the limit: refused
    assert not ge.check_legality(base_deal(), b)["roster"]["ok"]


def test_the_offseason_roster_ceiling_is_80_until_the_cutdown_then_65_again():
    """M-3307: the trade engine's offseason ceiling was the season's 65, so no offseason deal could take a team
    past 65 even though the mod carries 80 until the cut-down. Stage 5 is the cut-down and the preseason
    (LEAGUE_STAGE_GM_STAGE), where 65 binds again."""
    assert ge.roster_max("IN_SEASON") == 65
    assert ge.roster_max("OFFSEASON") == 80 and ge.roster_max("OFFSEASON", 1) == 80
    assert ge.roster_max("OFFSEASON", ge.DRAFT_STAGE) == 80 and ge.roster_max("DRAFT_DAY") == 80
    assert ge.roster_max("OFFSEASON", ge.POST_CUTDOWN_GM_STAGE) == 80
    b = star_books()
    while len(b["roster"][1]) < ge.ROSTER_MAX_OFFSEASON:       # a team at the offseason's 80
        pid = 5000 + len(b["roster"][1])
        b["players"][pid] = make_player(pid, 1, "LB", 60)
        b["roster"][1].append(pid)
    assert ge.roster_count(b, 1) == 80
    chk = ge.check_legality(base_deal(), b)["roster"]          # in season 80 is over 65: refused
    assert not chk["ok"] and "AAA 81 > 65" in chk["detail"]
    chk = ge.check_legality(base_deal(), dict(b, window="OFFSEASON", stage=2))["roster"]
    assert chk["ok"] and chk["release"].get("AAA")             # in the offseason 80 is the max: he releases first
    chk = ge.check_legality(base_deal(), dict(b, window="OFFSEASON", stage=ge.POST_CUTDOWN_GM_STAGE))["roster"]
    assert chk["ok"] and chk["release"].get("AAA")             # stage 5 runs at PRESEASON: 80 still binds


def test_injured_reserve_does_not_count_toward_the_roster_max():
    # a full roster plus players on IR (PC rosters: IR players stay Signed on the team)
    b = star_books()
    while len(b["roster"][1]) < ge.ROSTER_MAX_IN_SEASON:
        pid = 5000 + len(b["roster"][1])
        b["players"][pid] = make_player(pid, 1, "LB", 60)
        b["roster"][1].append(pid)
    ir = {}
    for pid in (6001, 6002, 6003):
        b["players"][pid] = make_player(pid, 1, "LB", 60)
        b["roster"][1].append(pid)
        ir[pid] = {"weeks_remaining": 8, "is_ir": True, "week": WEEK, "team_id": 1}
    b["injuries"] = ir
    b = ge.finish_books(b)
    assert ge.roster_count(b, 1) == ge.ROSTER_MAX_IN_SEASON
    chk = ge.check_legality(base_deal(), b)["roster"]                   # max active + 3 IR: one over, release first
    assert chk["ok"] and "AAA" in chk["release"]


def test_a_player_on_injured_reserve_moves_without_counting():
    b = star_books(injuries={STAR: {"weeks_remaining": 10, "is_ir": True, "week": WEEK, "team_id": 2}})
    before = ge.roster_count(b, 1), ge.roster_count(b, 2)
    assert ge.roster_after(base_deal(), b) == {1: before[0], 2: before[1]}


def test_qb_slot_minimum():
    b = star_books()
    qbs = [pid for pid in b["roster"][2] if b["players"][pid]["group"] == "QB"]
    d = deal([pl(q, 2, 1) for q in qbs] + [pk(1, 1, 1, 2)])
    assert not ge.check_legality(d, b)["slots"]["ok"]


def test_a_pick_only_deal_never_fails_the_qb_k_p_slots_rule():
    """audit-cp M-4514 F2 MED: a team's existing QB/K/P hole refused every pick-only package.

    The slots rule counted the team's current book for every deal, so a pick-for-pick package was
    refused over a hole it could not make ("BBB no K; BBB no P") — and on a draft-day snapshot
    that was every package that passed `accepts`, so the tuning DRAFT_DAY channel stored 0 rows.
    A deal with no PLAYER asset leaves both books untouched, so it now passes the rule; a deal
    that moves a player still counts the same hole exactly as before.
    """
    b = star_books()
    for pid in [pid for pid in b["roster"][2] if b["players"][pid]["group"] in ("K", "P")]:
        b["roster"][2].remove(pid)
    pick_only = deal([pk(1, 1, 1, 2), pk(2, 2, 2, 1)])
    chk = ge.check_legality(pick_only, b)
    assert chk["slots"] == {"ok": True, "detail": "no players move"}
    assert all(v["ok"] for k, v in chk.items() if k != "shape")      # the in-season shape rule is separate
    assert not ge.check_legality(deal([pl(STAR, 2, 1), pk(4, 1, 1, 2)]), b)["slots"]["ok"]


def test_an_auto_approved_tuning_deal_prints_no_console_steps(capsys):
    """audit-cp M-4514 F2 NIT: the league office writes a tuning CPU deal in the same ingest, but the
    print still told JR to switch a team to user control and click Made it in Madden."""
    b = star_books()
    d = dict(base_deal(), da=1_000_000, db=1_000_000, legality={})
    rat = {"headline": "h", "rationale_a": "a", "rationale_b": "b"}
    ge.print_proposal(b, d, rat, ge.cap_effects(d, b), ["pick:1", "auto_approved"])
    auto = capsys.readouterr().out
    assert "auto-approved" in auto and "user control" not in auto and "Made it" not in auto
    ge.print_proposal(b, d, rat, ge.cap_effects(d, b), ["pick:1"])
    live = capsys.readouterr().out
    assert "Options > User Teams" in live and "Click Made it." in live


def test_deadline_fails():
    b = star_books(week=ge.TRADE_DEADLINE_WEEK + 1)
    assert not ge.check_legality(base_deal(), b)["deadline"]["ok"]


def test_pick_ownership_fails():
    b = star_books()
    b["picks"][(2037, 4, 1)] = 2                           # AAA's 4th already belongs to BBB
    assert not ge.check_legality(base_deal(), b)["picks"]["ok"]


def test_double_booking_fails():
    other = {"id": 77, "status": "PROPOSED", "assets": [pl(STAR, 2, 1)]}
    b = star_books(open_=[other])
    assert not ge.check_legality(base_deal(), b)["booking"]["ok"]
    assert ge.check_legality(base_deal(), b, ignore_booking={("P", STAR)})["booking"]["ok"]


def test_fairness_fails():
    b = books(extra=[make_player(STAR, 2, "WR", 92, age=25, hit=1_000_000, end=2039)])
    lopsided = deal([pl(STAR, 2, 1), pk(7, 1, 1, 2)])
    assert not ge.check_legality(lopsided, b, ge.Valuer(b, FITS))["fairness"]["ok"]


def test_injured_player_not_tradeable():
    b = star_books(injuries={STAR: {"weeks_remaining": 1, "is_ir": False, "week": 4, "team_id": 2}})
    assert not ge.check_legality(base_deal(), b)["tradeable"]["ok"]


def test_acceptance_needs_both_sides():
    b = star_books()
    v = ge.Valuer(b, FITS)
    gift = deal([pl(STAR, 2, 1)])                          # nothing back: B says no
    ok, da, db = ge.accepts(gift, v, b)
    assert da > 0 and db < 0 and not ok
    swap = deal([pl(STAR, 2, 1), pk(1, 1, 1, 2), pk(2, 1, 1, 2)])
    ok, da, db = ge.accepts(swap, v, b)
    assert ok == (da >= ge.threshold(b["ctx"][1]) and db >= ge.threshold(b["ctx"][2]))


def test_dead_money_counts_against_the_sender():
    b = star_books()
    v = ge.Valuer(b, FITS)
    _, db0, _, _ = ge.deltas(base_deal(), v)
    b2 = star_books()
    b2["players"][STAR]["contract"]["cut_penalty"] = 10_000_000
    _, db1, _, _ = ge.deltas(base_deal(), ge.Valuer(b2, FITS))
    assert db1 < db0


def test_injury_trigger_only_for_contend_starter():
    qb = 101                                               # AAA's starting QB
    inj = {qb: {"weeks_remaining": 6, "is_ir": False, "week": 4, "team_id": 1}}
    b = books(injuries=inj)
    assert ge.injury_triggers(b)[1]["group"] == "QB"
    b = books(direction_a="RETOOL", injuries=inj)
    assert 1 not in ge.injury_triggers(b)
    short = {qb: {"weeks_remaining": 2, "is_ir": False, "week": 4, "team_id": 1}}
    assert 1 not in ge.injury_triggers(books(injuries=short))


def test_budget_mean_over_seeded_seasons():
    # With IN_SEASON_TARGET=30 (1.5x of 20, M-3766) and TALK_STALL=0.60, a full season simulates ~22.4 executed
    # trades (inside the 1.5x band [7.5, 31.5]), with ~58% in weeks 7-8 and mostly rentals.
    r = ge.simulate_season(0.6, 2000, detail=True)
    assert 15 <= r["mean"] <= 26 and 7.5 <= r["mean"] <= 31.5
    late = r["by_week"][7] + r["by_week"][8]
    assert 0.5 <= late / r["mean"] <= 0.7
    assert r["by_shape"]["RENTAL"] > 4 * r["by_shape"]["SWAP"] > 0
    assert r["by_shape"]["BLOCKBUSTER"] <= ge.MAX_BLOCKBUSTERS
    assert ge.simulate_season(0.6, 300) == ge.simulate_season(0.6, 300)


def test_budget_is_seeded_and_capped():
    a = ge.weekly_budget(2036, 7, 0, 0, 0)
    assert a == ge.weekly_budget(2036, 7, 0, 0, 0)
    assert a["n"] <= ge.max_new(7)
    assert ge.weekly_budget(2036, 7, 0, 0, ge.IN_SEASON_MAX_OPEN)["n"] == 0
    assert ge.max_new(8) > ge.max_new(7) > ge.max_new(5) == ge.MAX_NEW_PER_WEEK
    assert ge.week_shape(8) == 6 and ge.week_shape(7) == 3 and ge.week_shape(3) == 1
    assert ge.scaled_target(17, 4) < 17 and ge.scaled_target(17, 1) == 17


def test_in_season_pacing_constants_scaled_1_5x():
    """M-3766: in-season trade pacing constants scaled 1.5x."""
    assert ge.IN_SEASON_TARGET == 30
    assert ge.MAX_NEW_PER_WEEK == 6
    assert ge.MAX_OPEN == 9
    assert ge.IN_SEASON_MAX_NEW == {7: 12, 8: 21}
    assert ge.IN_SEASON_MAX_OPEN == 24


def test_in_season_target_is_tuned_only_on_a_tuning_database():
    """M-4718 N1: the tuned in-season target applies on a tuning database only; the live franchise keeps JR's
    M-3766 30 byte for byte, and the tuned value stays inside the A4.in_season gate (3-25)."""
    from engines.tuning import decision_compare as dc
    assert ge.IN_SEASON_TARGET == 30
    assert dc.A4_SEASON_LO <= ge.IN_SEASON_TUNE_TARGET <= dc.A4_SEASON_HI
    assert ge.in_season_target() == 30 and ge.in_season_target(False) == 30
    assert ge.in_season_target(True) == ge.IN_SEASON_TUNE_TARGET


def test_run_budget_hands_the_tuned_in_season_target_to_weekly_budget():
    """`weekly_budget`'s target is resolved at call time, never bound at import: a tuning connection draws the
    tuned 20, a live connection 30, and `run_budget` passes it explicitly (ART-0012's suggested fix)."""
    tune_cur, live_cur = TuningCursor(), TuningCursor("madden_mu2026")
    assert ge.run_budget(tune_cur, 2028, 7, "IN_SEASON", None, 0, 0, 0)[0] == \
        ge.weekly_budget(2028, 7, 0, 0, 0, target=ge.IN_SEASON_TUNE_TARGET)
    assert ge.run_budget(live_cur, 2028, 7, "IN_SEASON", None, 0, 0, 0)[0] == \
        ge.weekly_budget(2028, 7, 0, 0, 0, target=ge.IN_SEASON_TARGET)
    # same seed and state: the tuning target's advertised target is never above the live one
    assert all(ge.weekly_budget(2028, w, 0, 0, 0, target=ge.IN_SEASON_TUNE_TARGET)["target"] <=
               ge.weekly_budget(2028, w, 0, 0, 0, target=ge.IN_SEASON_TARGET)["target"]
               for w in range(1, ge.TRADE_DEADLINE_WEEK + 1))


class _Info:
    def __init__(self, dbname):
        self.dbname = dbname


class _Conn:
    def __init__(self, dbname):
        self.info = _Info(dbname)


class TuningCursor:
    """A connection stand-in whose database name is what `is_tuning_cur` reads (no queries are made)."""
    def __init__(self, dbname="madden_tune_builder_209"):
        self.connection = _Conn(dbname)


def test_accepts_and_the_initiator_pass_the_tuning_flag(monkeypatch):
    """M-4690 W4: `accepts` / `initiator_accepts` must hand `threshold` the books' tuning flag; nothing failed if
    they silently dropped it, so the tuned bar was never actually exercised through the acceptance paths."""
    seen = []
    orig = ge.threshold

    def spy(ctx, urgent=False, window="IN_SEASON", tuning=False):
        seen.append(tuning)
        return orig(ctx, urgent, window, tuning)
    monkeypatch.setattr(ge, "threshold", spy)
    b = star_books()
    b["window"], b["tuning"] = "OFFSEASON", True
    ge.accepts(base_deal(), ge.Valuer(b, FITS), b)
    ge.initiator_accepts(base_deal(), ge.Valuer(b, FITS), b)
    assert seen == [True, True, True]                                       # both sides, then the initiator
    b["tuning"] = False
    ge.accepts(base_deal(), ge.Valuer(b, FITS), b)
    assert seen[-2:] == [False, False]


def test_read_books_sets_the_tuning_flag(monkeypatch):
    """M-4690 W4: the construction dispatch and the acceptance bar read `b["tuning"]`; dropping it in `read_books`
    left them on the default with nothing red."""
    class Cur:
        def execute(self, q, a=None):
            return self

        def fetchall(self):
            return []

        def fetchone(self):
            return (0, 0, None)
    monkeypatch.setattr(ge, "load_season_stats", lambda cur, season: {})
    monkeypatch.setattr(ge, "load_team_form", lambda cur, season, week: {})
    monkeypatch.setattr(ge, "read_cap", lambda *a, **k: {})
    monkeypatch.setattr(tv, "read_players", lambda *a, **k: {})
    monkeypatch.setattr(ge, "is_tuning_cur", lambda cur: True)
    b = ge.read_books(Cur(), 2036, ge.OFFSEASON_WEEK, "OFFSEASON", 1)
    assert b["tuning"] is True


def test_a_tuning_offseason_recheck_honours_the_floor_slack():
    """JR, 2026-12-12 (M-4692 ruling 2 / M-4690 W7): a CPU GM may agree up to $2.5M below its floor through
    `gm_talks.CPU_FLOOR_SLACK`, so a tuning offseason re-check must not expire that deal. Live and in-season keep
    the full bar, and a deal more than the slack below still expires."""
    b = books(direction_a="REBUILD", direction_b="CONTEND")
    b["window"] = "OFFSEASON"
    b["picks"][(2037, 1, 1)] = 1
    assets = [pk(1, 1, 1, 2), pk(1, 2, 2, 1)]
    d = deal(assets)
    da, db, _, _ = ge.deltas(d, ge.Valuer(b, FITS))
    gap = ge.threshold(b["ctx"][2], False, "OFFSEASON") - db
    assert 0 < gap <= 2_500_000, (da, db, gap)          # BBB is inside the slack, below the full bar

    class Cur:
        def execute(self, q, a=None):
            pass
    prop = {"id": 12, "status": "APPROVED", "origin": "ENGINE", "team_a_id": 1, "team_b_id": 2,
            "trade_window": "OFFSEASON", "assets": assets}
    b["open"] = [dict(prop)]
    out = ge.recheck_open(Cur(), b, valuer=ge.Valuer(b, FITS))              # live: the full bar expires it
    assert out and out[0][0] == 12 and out[0][1].startswith("no longer accepted: BBB surplus")
    b["open"] = [dict(prop)]
    b["tuning"] = True
    assert ge.recheck_open(Cur(), b, valuer=ge.Valuer(b, FITS)) == []       # tuning offseason: inside the slack
    b["open"] = [dict(prop)]
    b["window"] = "IN_SEASON"                                              # in season keeps the full bar
    assert ge.recheck_open(Cur(), b, valuer=ge.Valuer(b, FITS))[0][0] == 12
    b["window"] = "OFFSEASON"
    import engines.gm_talks as gt
    orig = gt.CPU_FLOOR_SLACK
    try:
        gt.CPU_FLOOR_SLACK = 0
        b["open"] = [dict(prop)]
        assert ge.recheck_open(Cur(), b, valuer=ge.Valuer(b, FITS))[0][0] == 12   # beyond the slack: expires
    finally:
        gt.CPU_FLOOR_SLACK = orig


def test_a_counter_executed_deal_need_not_pass_the_fairness_band():
    """JR, 2026-12-12 (M-4692 ruling 3): the counter paths leave the fairness band out on purpose, so a negotiated
    deal that sits outside it is legitimate and the re-check must not retire it. An engine search deal still
    expires on fairness, and the talks flag exempts fairness only, not the rest of legality."""
    star = make_player(STAR, 2, "WR", 88, age=27, hit=8_000_000, end=2039)
    b = books(direction_a="CONTEND", direction_b="REBUILD", extra=[star])
    b["window"], b["stage"], b["tuning"] = "OFFSEASON", ge.DRAFT_STAGE, True
    b["picks"][(2037, 1, 1)] = 1
    assets = [pl(STAR, 2, 1), pk(1, 1, 1, 2)]              # both sides gain, league value lopsided
    v = ge.Valuer(b, FITS)
    da, db, _, _ = ge.deltas(deal(assets), v)
    assert da >= 0 and db >= 0 and not ge.check_legality(deal(assets), b, v)["fairness"]["ok"]

    class Cur:
        def execute(self, q, a=None):
            pass
    base = {"id": 13, "status": "APPROVED", "origin": "ENGINE", "team_a_id": 1, "team_b_id": 2,
            "trade_window": "OFFSEASON", "assets": assets}
    b["open"] = [dict(base, flags=["talks:77", "auto_approved"])]
    assert ge.recheck_open(Cur(), b, valuer=v) == []                        # negotiated: kept
    b["open"] = [dict(base, flags=["auto_approved"])]                      # fairness is a search gate, not a
    assert ge.recheck_open(Cur(), b, valuer=v) == []                        # re-check gate (no valuer to it)
    b["open"] = [dict(base, flags=["talks:77"])]
    b["picks"].pop((2037, 1, 1))                                           # the other checks still apply
    out = ge.recheck_open(Cur(), b, valuer=v)
    assert out and out[0][0] == 13 and out[0][1].startswith("no longer legal: picks")


def test_a_negative_widening_scale_cannot_open_the_bar(monkeypatch):
    """M-4690 W4: a negative `OFFSEASON_TUNE_THETA_SCALE` would make θ_T negative, so every deal would clear it.
    The scale is clamped at 0."""
    monkeypatch.setattr(ge, "OFFSEASON_TUNE_THETA_SCALE", -0.5)
    b = star_books()
    b["window"], b["tuning"] = "OFFSEASON", True
    for t in (1, 2):
        assert ge.threshold(b["ctx"][t], False, "OFFSEASON", True) >= 0
        assert ge.threshold(b["ctx"][t], False, "IN_SEASON", True) > 0     # in season is never scaled


def test_offseason_constants_are_tuning_gated():
    """JR, 2026-12-11 (M-4632 F1): the tuned offseason pacing applies on a tuning database only; the live franchise
    keeps the parent's target, caps and one pass."""
    assert ge.OFFSEASON_LIVE_RANGE == (15, 20) and ge.OFFSEASON_TUNE_RANGE == (95, 110)
    assert ge.OFFSEASON_LIVE_MAX_NEW == 6 == ge.MAX_NEW_PER_WEEK
    assert ge.OFFSEASON_LIVE_MAX_OPEN == 9 == ge.MAX_OPEN
    assert ge.OFFSEASON_TUNE_MAX_NEW == 12 and ge.OFFSEASON_TUNE_MAX_OPEN == 24
    assert ge.is_tuning_cur(TuningCursor()) and not ge.is_tuning_cur(TuningCursor("madden_mu2026"))
    assert not ge.is_tuning_cur(object())                                  # a test double is the live path
    # the live target and caps are the parent's, whatever the tuned constants say
    live = ge.offseason_budget(2036, 1, 0, 0, 0)
    tuned = ge.offseason_budget(2036, 1, 0, 0, 0, tuning=True)
    assert 15 <= live["target"] <= 20 and live["passes"] == 1
    assert 95 <= tuned["target"] <= 110 and tuned["passes"] == ge.OFFSEASON_PASSES
    assert ge.offseason_budget(2036, 1, 0, 0, ge.OFFSEASON_LIVE_MAX_OPEN)["n"] == 0
    assert ge.offseason_budget(2036, 1, 0, 0, ge.OFFSEASON_LIVE_MAX_OPEN, passes=1, tuning=True)["n"] > 0
    # the stage's expectation is whole; each pass draws its share of it
    assert abs(tuned["e_w"] - tuned["target"] / 7) < 1e-2
    assert abs(tuned["pass_e"] - tuned["target"] / 7 / ge.OFFSEASON_PASSES) < 1e-2
    # each pass draws its own count from its own seed, so a stage can be explored over passes
    counts = {ge.offseason_budget(2036, 1, 0, 0, 0, passes=3, pass_no=p)["n"] for p in (1, 2, 3)}
    assert len(counts) > 1


def test_live_offseason_rerun_adds_nothing_but_a_tuning_pass_paces_per_pass():
    """M-4632 F1: the live path keeps the parent's `made_this_week` subtraction on a same-stage rerun; a tuning
    database runs one search a pass, so nothing is subtracted (deal_hash filters a repeated deal)."""
    assert ge.new_proposals(12, 4, "OFFSEASON", tuning=False) == 8
    assert ge.new_proposals(12, 4, "OFFSEASON", tuning=True) == 12
    assert ge.new_proposals(12, 4, "IN_SEASON", tuning=True) == 8
    assert ge.new_proposals(3, 4, "IN_SEASON", tuning=False) == 0


def test_budget_passes_are_read_at_call_time(monkeypatch):
    """M-4632 F4: `run_budget` must hand `offseason_budget` the pass count the run really makes. The old default
    bound `OFFSEASON_PASSES` at import, so a six-pass run each ran the whole stage budget and the 1/passes split was
    never exercised; changing the constant now changes the split, at the call site, without a reload."""
    live_cur, tune_cur = TuningCursor("madden_mu2026"), TuningCursor()
    monkeypatch.setattr(ge, "OFFSEASON_PASSES", 6)
    bud, cap = ge.run_budget(tune_cur, 2029, ge.OFFSEASON_WEEK, "OFFSEASON", 1, 0, 0, 0, pass_no=2)
    assert bud["passes"] == 6 and bud["pass"] == 2 and cap == ge.OFFSEASON_TUNE_MAX_OPEN
    assert abs(bud["pass_e"] - bud["e_w"] / 6) < 1e-2                    # the split is actually exercised
    live_bud, live_cap = ge.run_budget(live_cur, 2029, ge.OFFSEASON_WEEK, "OFFSEASON", 1, 0, 0, 0)
    assert live_bud["passes"] == 1 and live_cap == ge.MAX_OPEN          # the live path never multiplies passes
    assert ge.run_budget(live_cur, 2028, 7, "IN_SEASON", None, 0, 0, 0)[0]["n"] == \
        ge.weekly_budget(2028, 7, 0, 0, 0)["n"]                          # in season is unchanged


def test_league_office_stage_runs_one_pass_live_and_the_tuned_count_on_a_tuning_db(monkeypatch):
    """M-4574/M-4632: a stage runs one engine pass live (the parent) and OFFSEASON_PASSES on a tuning database."""
    calls = []

    def fake_run_week(cur, season, week, **kw):
        calls.append((kw.get("stage"), kw.get("pass_no")))
        return {"proposals": [], "expired": [], "talks": {}}

    monkeypatch.setattr(ge, "run_week", fake_run_week)
    monkeypatch.setattr(ge, "league_window", lambda cur: (2036, ge.OFFSEASON_WEEK, "OFFSEASON"))
    monkeypatch.setattr(ge, "read_stage", lambda cur, season: 0)
    out = ge.run_league_office_stage(TuningCursor("madden_mu2026"), "PRESEASON", log=lambda *_: None)
    assert [n for n, _ in out] == [1, 2, 3, 4, 5]
    assert calls == [(st, 1) for st in range(1, len(ge.OFFSEASON_STAGES) + 1)]
    calls.clear()
    out = ge.run_league_office_stage(TuningCursor(), "PRESEASON", log=lambda *_: None)
    assert [n for n, _ in out] == [1, 2, 3, 4, 5]
    assert calls == [(st, p) for st in range(1, len(ge.OFFSEASON_STAGES) + 1)
                     for p in range(1, ge.OFFSEASON_PASSES + 1)]


def test_rerun_same_seed_no_duplicate():
    b = star_books()
    v = ge.Valuer(b, FITS)
    d = base_deal()
    first = ge.evaluate([d], b, v)
    b["hashes"].add(ge.deal_hash(d["a"], d["b"], d["assets"]))
    assert ge.evaluate([d], b, v) == []
    assert ge.deal_hash(1, 2, d["assets"]) == ge.deal_hash(2, 1, list(reversed(d["assets"])))
    del first


def test_expiry_after_week_and_at_deadline():
    props = [{"id": 1, "status": "PROPOSED", "expires_week": 4, "trade_window": "IN_SEASON"},
             {"id": 2, "status": "APPROVED", "expires_week": 5, "trade_window": "IN_SEASON"},
             {"id": 3, "status": "EXECUTED", "expires_week": 3, "trade_window": "IN_SEASON"}]
    assert [p for p, _ in ge.expire_stale(props, 5)] == [1]
    assert [p for p, _ in ge.expire_stale(props, ge.TRADE_DEADLINE_WEEK + 1)] == [1, 2]


def test_an_auto_approved_proposal_survives_the_week_change():
    """A talk-agreed CPU deal waits for the league office's retry (§2.5), so expire_stale leaves it alone; every
    other APPROVED proposal still expires (V2.11 U8)."""
    props = [{"id": 1, "status": "APPROVED", "expires_week": 4, "trade_window": "IN_SEASON",
              "flags": ["talks:7", "auto_approved"]},
             {"id": 2, "status": "APPROVED", "expires_week": 4, "trade_window": "IN_SEASON", "flags": []},
             {"id": 3, "status": "APPROVED", "expires_week": 4, "trade_window": "IN_SEASON"}]
    assert [p for p, _ in ge.expire_stale(props, 6)] == [2, 3]
    assert [p for p, _ in ge.expire_stale(props, ge.TRADE_DEADLINE_WEEK + 1)] == [2, 3]


def test_search_finds_legal_accepted_deal():
    b = star_books()
    v = ge.Valuer(b, FITS)
    cands = ge.evaluate(ge.buy_deals(b, v, 1), b, v)
    assert cands and all(ge.legal(c["legality"]) for c in cands)
    best = ge.choose(cands, __import__("random").Random(1))
    assert any(x.get("player_id") == STAR for x in best["assets"])
    assert ge.steps_text(b, best)[-1] == "Click Made it."


def test_user_team_with_suggestions_off_is_left_out():
    b = star_books()
    b["gm"][2]["user_controlled"], b["gm"][2]["suggestions_on"] = True, False
    v = ge.Valuer(b, FITS)
    assert ge.buy_deals(b, v, 1) == []


# ---------------------------------------------------------------- division rivals (JR, 2026-10-20) ----
def rivals(div_b="AFC East", conf_b="AFC", **kw):
    b = kw.pop("books", None) or star_books(**kw)
    b["teams"][1].update(conference="AFC", division="AFC East")
    b["teams"][2].update(conference=conf_b, division=div_b)
    return b


def test_elite_player_never_moves_inside_the_division():
    b = rivals(books=books(extra=[make_player(STAR, 2, "WR", 92, age=27, hit=5_000_000, end=2037)]))
    d = deal([pl(STAR, 2, 1), pk(1, 1, 1, 2), pk(2, 1, 1, 2)])
    chk = ge.check_legality(d, b)
    assert not chk["division"]["ok"] and "elite" in chk["division"]["detail"] and "AFC East" in chk["division"]["detail"]
    other = rivals(div_b="AFC North", books=books(extra=[make_player(STAR, 2, "WR", 92, age=27, hit=5_000_000, end=2037)]))
    assert ge.check_legality(d, other)["division"]["ok"]                    # same conference: allowed


def test_depth_player_inside_the_division_is_allowed_but_discounted():
    d = base_deal()                                                         # an 82 OVR receiver, below the elite line
    same, apart, conf = rivals(), rivals(div_b="NFC East", conf_b="NFC"), rivals(div_b="AFC West")
    assert ge.check_legality(d, same)["division"]["ok"]
    _, db_same, _, _ = ge.deltas(d, ge.Valuer(same, FITS))
    _, db_conf, _, _ = ge.deltas(d, ge.Valuer(conf, FITS))
    _, db_apart, _, lb = ge.deltas(d, ge.Valuer(apart, FITS))
    league_sent = ge.Valuer(apart, FITS).league(pl(STAR, 2, 1))
    assert round(db_apart - db_same) == round(ge.DIVISION_TAX * league_sent)    # the sender pays the rival tax
    assert round(db_apart - db_conf) == round(ge.CONFERENCE_TAX * league_sent)
    assert db_same < db_conf < db_apart


def test_proposal_1_shape_is_expired_by_the_recheck():
    """Jets get MIKE Jerome Pearman (96) from the Patriots for CB James Streets (76) and two firsts: AFC East."""
    pearman = make_player(9001, 2, "LB", 96, age=30, hit=2_400_000, end=2036)
    streets = make_player(9002, 1, "CB", 76, age=23, hit=2_700_000, end=2037)
    open_ = [{"id": 1, "status": "PROPOSED", "team_a_id": 1, "team_b_id": 2, "trade_window": "IN_SEASON",
              "expires_week": 4, "assets": [pl(9001, 2, 1), pl(9002, 1, 2), pk(1, 1, 1, 2),
                                            pk(1, 1, 1, 2, season=2038)]}]
    b = rivals(books=books(extra=[pearman, streets], open_=open_))
    b["picks"][(2038, 1, 1)] = 1

    class Cur:
        def __init__(self):
            self.sql = []

        def execute(self, q, a=None):
            self.sql.append((q, a))
    cur = Cur()
    out = ge.recheck_open(cur, b)
    assert len(out) == 1 and out[0][0] == 1
    assert out[0][1].startswith("no longer legal: division same division (AFC East): Player 9001 (96 OVR) is elite")
    assert cur.sql and cur.sql[0][1][:2] == ("EXPIRED", out[0][1])
    assert ge.recheck_open(Cur(), b, dry_run=True) == out                    # a dry run reports the same, writes nothing


def test_rookie_is_not_traded_in_his_rookie_season():
    """JR, 2026-10-20 (proposal #2 offered his rookie Amari Anderson): no in-season trade of a rookie."""
    b = star_books()
    b["players"][STAR]["yoe"] = 0
    chk = ge.check_legality(base_deal(), b)
    assert not chk["tradeable"]["ok"] and "rookie season" in chk["tradeable"]["detail"]
    assert not ge.free_player(b, STAR)
    off = star_books()
    off["players"][STAR]["yoe"] = 0
    off["window"] = "OFFSEASON"                                             # his rookie year is over
    assert ge.free_player(off, STAR)
    b["players"][STAR]["yoe"] = 1                                           # a second-year player can move
    assert ge.check_legality(base_deal(), b)["tradeable"]["ok"]


def test_team_keeps_its_x_factor_rotation_player():
    """JR, 2026-10-20 (proposal #3): the Panthers wouldn't send their Superstar X-Factor 87 DT (a third DT on a deep
    line) for an 80 Star edge and late picks. Same shape: AAA's 87 X-Factor DT behind two better DTs."""
    wagner = make_player(9101, 1, "DT", 87, age=25, hit=8_390_000, end=2039)
    wagner["dev"] = "Superstar X-Factor"
    roseman = make_player(9102, 2, "EDGE", 80, age=23, hit=3_280_000, end=2038)
    roseman["dev"] = "Star"
    b = books(extra=[wagner, roseman, make_player(9103, 1, "DT", 90), make_player(9104, 1, "DT", 89)])
    d = deal([pl(9102, 2, 1), pk(2, 2, 2, 1), pk(6, 2, 2, 1), pl(9101, 1, 2)])
    v = ge.Valuer(b, FITS)
    assert 9101 in b["ctx"][1]["rotation_ids"] or tv.utility(wagner, b["ctx"][1]) == tv.ROTATION_U
    ok, da, db = ge.accepts(d, v, b)
    assert not ok and da < ge.threshold(b["ctx"][1])


def test_recheck_expires_a_deal_a_gm_no_longer_accepts():
    wagner = make_player(9101, 1, "DT", 87, age=25, hit=8_390_000, end=2039)
    wagner["dev"] = "Superstar X-Factor"
    roseman = make_player(9102, 2, "EDGE", 80, age=23, hit=3_280_000, end=2038)
    assets = [pl(9101, 1, 2), pk(2, 2, 2, 1)]                 # a ladder-priced rental: R2 for a young 87
    open_ = [{"id": 3, "status": "PROPOSED", "origin": "ENGINE", "team_a_id": 1, "team_b_id": 2,
              "trade_window": "IN_SEASON", "expires_week": 4, "assets": assets}]
    b = books(extra=[wagner, roseman, make_player(9103, 1, "DT", 90), make_player(9104, 1, "DT", 89)], open_=open_)

    class Cur:
        def execute(self, q, a=None):
            pass
    out = ge.recheck_open(Cur(), b, valuer=ge.Valuer(b, FITS))
    assert out and out[0][0] == 3 and out[0][1].startswith("no longer accepted: AAA surplus")
    assert ge.recheck_open(Cur(), b) == []                          # without a valuer: legality only
    user = [dict(open_[0], origin="USER")]
    b2 = books(extra=[wagner, roseman, make_player(9103, 1, "DT", 90), make_player(9104, 1, "DT", 89)], open_=user)
    assert ge.recheck_open(Cur(), b2, valuer=ge.Valuer(b2, FITS)) == []   # JR's own trades aren't second-guessed


def test_a_draft_day_deal_is_not_re_priced_by_the_stage_recheck():
    """M-4690 W1 (HIGH): the pick on the clock is worth the buyer's premium only in `run_draft_day`'s books
    (`on_clock` / `draft_premiums`); the stage-4 books that re-check it have no clock, so re-pricing expired all ten
    approved draft-day deals before the league office wrote them. DRAFT_DAY is kept now, OFFSEASON is still
    re-priced, and a pick that is no longer there still fails legality."""
    b = books(direction_a="REBUILD", direction_b="CONTEND")
    b["window"], b["stage"] = "OFFSEASON", ge.DRAFT_STAGE
    b["picks"][(2037, 1, 1)] = 1
    assets = [pk(1, 1, 1, 2), pk(1, 2, 2, 1)]                   # the on-clock R1 for BBB's R1
    draft = dict(b, window="DRAFT_DAY", on_clock=((2037, 1, 1), 1), draft_premiums={2: ge.DRAFT_DAY_PREMIUM})
    assert ge.accepts(deal(assets), ge.Valuer(draft, FITS), draft)[0]        # clears only with the premium
    assert not ge.accepts(deal(assets), ge.Valuer(b, FITS), b)[0]

    class Cur:
        def __init__(self):
            self.sql = []

        def execute(self, q, a=None):
            self.sql.append((q, a))
    prop = {"id": 11, "status": "APPROVED", "origin": "ENGINE", "team_a_id": 1, "team_b_id": 2,
            "trade_window": "DRAFT_DAY", "assets": assets}
    b["open"] = [dict(prop)]
    cur = Cur()
    assert ge.recheck_open(cur, b, valuer=ge.Valuer(b, FITS)) == []          # kept: legality and rejected only
    assert cur.sql == []                                                    # and nothing written
    b["open"] = [dict(prop, trade_window="OFFSEASON")]                     # the same deal as a stage deal
    out = ge.recheck_open(Cur(), b, valuer=ge.Valuer(b, FITS))
    assert out and out[0][0] == 11 and out[0][1].startswith("no longer accepted: BBB surplus")
    b["open"] = [dict(prop)]
    b["picks"][(2037, 1, 1)] = 2                                            # the pick has moved on
    out = ge.recheck_open(Cur(), b, valuer=ge.Valuer(b, FITS))
    assert out and out[0][0] == 11 and out[0][1].startswith("no longer legal: picks")


# ------------------------------------------------------- team control (D8, §2.10) ----
def test_team_control_comes_from_the_registry_when_it_has_an_entry(monkeypatch):
    b = books()
    monkeypatch.setattr("engines.front_office.controlled_team_ids", lambda cur: {2})
    ge.apply_team_control(None, b)
    assert b["gm"][1]["user_controlled"] is False and b["gm"][2]["user_controlled"] is True
    assert all(gm["suggestions_on"] for gm in b["gm"].values())     # still from gm_team_settings
    b = books()
    b["gm"][1]["user_controlled"] = b["gm"][2]["user_controlled"] = True    # stale gm_team_settings rows
    monkeypatch.setattr("engines.front_office.controlled_team_ids", lambda cur: set())   # the all-CPU era
    ge.apply_team_control(None, b)
    assert b["gm"][1]["user_controlled"] is False and b["gm"][2]["user_controlled"] is False


def test_team_control_falls_back_to_gm_team_settings_without_an_entry(monkeypatch):
    b = books()
    b["gm"][2]["user_controlled"] = True
    monkeypatch.setattr("engines.front_office.controlled_team_ids", lambda cur: None)
    ge.apply_team_control(None, b)
    assert b["gm"][1]["user_controlled"] is False and b["gm"][2]["user_controlled"] is True


def test_read_books_applies_the_registry_overlay(monkeypatch):
    seen = []

    def fake_apply(cur, books):
        seen.extend(sorted(books["gm"]))
        return books

    class Cur:
        def __init__(self):
            self.last = ""

        def execute(self, q, a=None):
            self.last = " ".join(q.split())

        def fetchone(self):
            return (0, 0, None) if "count(*) FILTER" in self.last else (0,)

        def fetchall(self):
            if "FROM gm_profiles" in self.last:                     # (team_id, gm id, name, ... control, suggestions)
                return [(1, 11, "Ann A", 0.6, 0.5, 1.0, 0.0, {}, "", False, True),
                        (2, 22, "Bob B", 0.6, 0.5, 1.0, 0.0, {}, "", True, True)]
            return []
    monkeypatch.setattr(ge, "apply_team_control", fake_apply)
    try:
        ge.read_books(Cur(), SEASON, 5)
    except Exception:
        pass                                                        # the fake has no players; the overlay call is what matters
    assert seen == [1, 2]                                           # both GM rows reached the overlay


# ------------------------------------------------------- CPU-to-CPU talks (§2.6) ----
def _run_week(monkeypatch, b, dry_run=False, cand=None, resumed_teams=()):
    """run_week with every database boundary replaced: the search and the routing stay real."""
    calls = {"store": [], "talks": []}
    import engines.gm_direction as gd
    import engines.gm_talks as gt
    monkeypatch.setattr(ge, "read_proposals", lambda *a, **k: [])
    monkeypatch.setattr(ge, "expire_stale", lambda *a, **k: [])
    monkeypatch.setattr(ge, "read_books", lambda *a, **k: b)
    monkeypatch.setattr(ge, "recheck_open", lambda *a, **k: [])
    monkeypatch.setattr(ge, "injury_triggers", lambda books: {})
    monkeypatch.setattr(ge, "initiator_order", lambda books, rng: ([1], []))
    monkeypatch.setattr(ge, "store", lambda *a, **k: calls["store"].append(a) or 1)
    monkeypatch.setattr(ge.tv, "fits_from_db", lambda cur, season: FITS)
    monkeypatch.setattr(gd, "read_league", lambda *a, **k: {})
    monkeypatch.setattr(gd, "compute", lambda rows, week: {})
    monkeypatch.setattr(gd, "write", lambda *a, **k: None)
    if cand is not None:                                 # a scripted pick, for the flags a CPU deal carries
        monkeypatch.setattr(ge, "evaluate", lambda deals, books, valuer: [cand])
        monkeypatch.setattr(ge, "evaluate_initiator", lambda deals, books, valuer: [cand])
        monkeypatch.setattr(ge, "choose_shaped", lambda cands, rng: cands[0])
        monkeypatch.setattr(ge, "choose_shaped_opening", lambda cands, persona, rng, urgent=False: cands[0])
        monkeypatch.setattr(ge, "choose", lambda cands, rng: cands[0])
        monkeypatch.setattr(ge, "choose_opening", lambda cands, persona, rng, urgent=False: cands[0])

    def fake_resume(cur, books, valuer, rng, llm, log=None):
        calls["resumed"] = calls.get("resumed", 0) + 1
        return {"talks": [], "agreed": [], "stalled": [], "teams": set(resumed_teams)}

    def fake_talks(cur, books, valuer, deals, rng, llm, log=None):
        calls["talks"].append(list(deals))
        return {"talks": [{"id": 7, "status": "AGREED"}], "agreed": [7], "stalled": [], "teams": {1, 2}}
    monkeypatch.setattr(gt, "resume_talks", fake_resume)
    monkeypatch.setattr(gt, "run_talks", fake_talks)
    rep = ge.run_week(object(), SEASON, WEEK, dry_run=dry_run, log=lambda m: None)
    return rep, calls


def test_a_team_carrying_a_talk_cannot_open_a_second_deal(monkeypatch):
    """P1-17: the carried talks are resumed before the search, so their teams are already in `used` and the search
    offers them no new deal this week."""
    rep, calls = _run_week(monkeypatch, star_books(), resumed_teams={1, 2})
    assert calls["resumed"] == 1
    assert calls["talks"] == [[]] and calls["store"] == []
    assert rep["proposals"] == []


def test_cpu_to_cpu_picks_go_to_talks_instead_of_being_stored(monkeypatch):
    rep, calls = _run_week(monkeypatch, star_books())
    assert calls["store"] == []                                     # nothing PROPOSED for JR
    assert len(calls["talks"]) == 1 and len(calls["talks"][0]) == 1
    picked = calls["talks"][0][0]
    assert (picked["a"], picked["b"]) == (1, 2) and any(x.get("player_id") == STAR for x in picked["assets"])
    assert rep["proposals"] == [] and rep["talks"]["agreed"] == [7] and rep["talks"]["stalled"] == []


def test_a_cpu_pick_carries_the_stored_path_flags_onto_its_talk(monkeypatch):
    """A collected CPU pick keeps the stored path's shape / trade-request flags (advisory: and the LLM flags stay
    off), and a CPU blockbuster counts against the season cap across the run (V2.11 U8)."""
    b = star_books()
    cand = dict(deal([pl(STAR, 2, 1), pk(4, 1, 1, 2)]), hash="cpu-bb", da=1e6, db=-1e6, joint=-1e6,
                legality={}, shape="BLOCKBUSTER", request_id=55)
    rep, calls = _run_week(monkeypatch, b, cand=cand)
    picked = calls["talks"][0][0]
    assert "shape:BLOCKBUSTER" in picked["flags"] and "trade_request:55" in picked["flags"]
    assert not any(f.startswith(("advisory:", "llm_")) for f in picked["flags"])
    assert b["blockbusters"] == 1                                   # the cap holds within the run too
    assert rep["proposals"] == []


def test_a_cpu_pick_in_the_offseason_carries_its_stage():
    b = star_books()
    pick = dict(deal([pl(STAR, 2, 1), pk(4, 1, 1, 2)]), shape="RENTAL")
    flags, _caps = ge.proposal_flags(b, pick, "OFFSEASON", 3)
    assert "stage:3" in flags and "shape:RENTAL" in flags
    assert not any(f.startswith(("advisory:", "stage:")) for f in ge.proposal_flags(b, pick, "IN_SEASON", None)[0])


def test_a_deal_with_a_user_team_is_still_an_advisory_proposal(monkeypatch):
    b = star_books()
    b["gm"][1]["user_controlled"] = True
    rep, calls = _run_week(monkeypatch, b)
    assert calls["talks"] == [[]]                                   # no collected CPU deal; carried talks still run
    assert len(calls["store"]) == 1
    args = calls["store"][0]                                        # store(cur, books, pick, valuer, rationale, flags)
    pick = args[2]
    assert (pick["a"], pick["b"]) == (1, 2) and "advisory:AAA" in args[5]
    assert rep["proposals"] and rep["proposals"][0]["flags"] == args[5]


def test_cpu_deal_classification():
    b = books()
    assert ge.cpu_deal(b, deal([pl(STAR, 2, 1)]))
    b["gm"][2]["user_controlled"] = True
    assert not ge.cpu_deal(b, deal([pl(STAR, 2, 1)]))       # the sender is JR's team
    assert not ge.cpu_deal(b, deal([pl(STAR, 1, 2)]))       # the receiver is JR's team
    b["gm"][2]["user_controlled"] = False
    b["gm"][1]["user_controlled"] = True
    assert not ge.cpu_deal(b, deal([pl(STAR, 1, 2)]))


def test_a_dry_run_stores_no_proposal(monkeypatch):
    b = star_books()
    b["gm"][1]["user_controlled"] = True
    rep, calls = _run_week(monkeypatch, b, dry_run=True)
    assert calls["store"] == [] and rep["proposals"] and rep["proposals"][0]["id"] is None


def test_draft_day_and_round_entry_points_do_not_talk():
    import inspect
    for fn in (ge.run_draft_day, ge.run_draft_round):
        assert "talk_llm" not in inspect.signature(fn).parameters
        assert "run_talks" not in inspect.getsource(fn)


def test_decided_counts_stalled_but_rejected_players_do_not():
    class Cur:
        def __init__(self):
            self.sql = []

        def execute(self, q, a=None):
            self.sql.append(" ".join(q.split()))

        def fetchone(self):
            return (0, 0, None) if "count(*) FILTER" in self.sql[-1] else (0,)

        def fetchall(self):
            return []
    cur = Cur()
    try:
        ge.read_books(cur, SEASON, 5)
    except Exception:
        pass
    counts = [q for q in cur.sql if "count(*) FILTER (WHERE status = 'EXECUTED'" in q]
    assert counts and "IN ('EXECUTED', 'REJECTED', 'STALLED')" in counts[0]
    rejected = [q for q in cur.sql if "p.status = 'REJECTED'" in q]
    assert rejected and all("STALLED" not in q for q in rejected)


def test_simulate_season_with_talk_stall_stays_near_target():
    """The planner still reaches the season target at the old 25% breakdown assumption (the pre-P3-08 model);
    P3-08 replaced that *default* with the measured share, which plans ~13 a season (inside the 5-21 band).
    The constant's own value is pinned to the receipt by
    `test_talk_stall_is_the_measured_2036_breakdown_share`."""
    old_mean = 30.02                                                # seed 0, 2000 seasons at IN_SEASON_TARGET=30
    r = ge.simulate_season(0.6, 2000, detail=True, talk_stall=0.25)
    assert 27 <= r["mean"] <= 33
    assert abs(r["mean"] - old_mean) <= 2
    assert ge.simulate_season(0.6, 300, talk_stall=0.25) == ge.simulate_season(0.6, 300, talk_stall=0.25)


def test_player_jr_rejected_this_week_is_not_offered_again():
    b = star_books()
    b["rejected_players"] = {STAR}
    v = ge.Valuer(b, FITS)
    assert not any(any(x.get("player_id") == STAR for x in c["assets"]) for c in ge.evaluate(ge.buy_deals(b, v, 1), b, v))
    open_ = [{"id": 24, "status": "PROPOSED", "origin": "ENGINE", "team_a_id": 1, "team_b_id": 2,
              "trade_window": "IN_SEASON", "expires_week": 4, "assets": base_deal()["assets"]}]
    b = star_books(open_=open_)
    b["rejected_players"] = {STAR}

    class Cur:
        def execute(self, q, a=None):
            pass
    out = ge.recheck_open(Cur(), b)
    assert out == [(24, f"rejected this week: Player {STAR} was in a proposal JR rejected")]
    b["open"] = [dict(open_[0], origin="USER")]                 # JR's own deals aren't second-guessed
    assert ge.recheck_open(Cur(), b) == []


# --------------------------------------- rivalry x contention tax and unilateral search ----
def tax_books():
    """A bare book for the tax matrix: four teams across two conferences, three divisions."""
    return {"season": SEASON, "window": "IN_SEASON", "ctx": {}, "wl": {},
            "teams": {1: {"abbr": "AAA", "conference": "AFC", "division": "AFC East"},
                      2: {"abbr": "BBB", "conference": "AFC", "division": "AFC East"},
                      3: {"abbr": "CCC", "conference": "AFC", "division": "AFC North"},
                      4: {"abbr": "DDD", "conference": "NFC", "division": "NFC East"}},
            "ts": {}}


def status(b, tid, direction, wins=None, losses=None, proj=None):
    b["ts"][tid] = {"direction": direction, "proj_wins": proj}
    if wins is not None:
        b["wl"][tid] = (wins, losses)


def test_rivalry_and_contention_tax_matrix():
    b = tax_books()
    status(b, 1, "CONTEND")
    status(b, 4, "CONTEND")
    assert ge.contender_status(b, 1) == "CONTEND"
    # inter-conference: 0% unless both CONTEND (5%)
    assert ge.rival_tax(b, 1, 4) == ge.INTERCONF_CONTEND_TAX == 0.05
    assert ge.rival_tax(b, 4, 1) == 0.05
    status(b, 4, "REBUILD")
    assert ge.contender_status(b, 4) == "OUT"
    assert ge.rival_tax(b, 1, 4) == 0.0 and ge.rival_tax(b, 4, 1) == 0.0
    # same conference, different divisions
    status(b, 3, "REBUILD")
    assert ge.rival_tax(b, 1, 3) == ge.CONF_OUT_TAX == 0.05          # receiver OUT: not a playoff threat
    assert ge.rival_tax(b, 3, 1) == ge.CONFERENCE_TAX == 0.10        # OUT seller to a contender
    status(b, 3, "RETOOL", 2, 2)                                     # .500 RETOOL = HUNT
    assert ge.contender_status(b, 3) == "HUNT"
    assert ge.rival_tax(b, 3, 1) == ge.CONF_HUNT_TAX == 0.25         # both in the race, one HUNT
    assert ge.rival_tax(b, 1, 3) == 0.25
    status(b, 3, "CONTEND")
    assert ge.rival_tax(b, 1, 3) == ge.CONF_CONTEND_TAX == 0.40
    # same division
    status(b, 2, "REBUILD")
    assert ge.rival_tax(b, 1, 2) == ge.DIVISION_TAX == 0.50          # one OUT
    assert ge.rival_tax(b, 2, 1) == 0.50
    status(b, 2, "RETOOL", 3, 3)                                     # HUNT
    assert ge.contender_status(b, 2) == "HUNT"
    assert ge.rival_tax(b, 1, 2) == ge.DIV_HUNT_TAX == 0.65
    assert ge.rival_tax(b, 2, 1) == 0.65
    status(b, 2, "CONTEND")
    assert ge.rival_tax(b, 1, 2) == ge.DIV_CONTEND_TAX == 0.75
    # a losing RETOOL is OUT; the offseason HUNT test uses projected wins
    status(b, 3, "RETOOL", 1, 3)
    assert ge.contender_status(b, 3) == "OUT"
    b["window"] = "OFFSEASON"
    status(b, 3, "RETOOL", proj=9)
    assert ge.contender_status(b, 3) == "HUNT"
    status(b, 3, "RETOOL", proj=7)
    assert ge.contender_status(b, 3) == "OUT"


def test_division_contenders_block_starter_trades_in_season():
    starter = make_player(9300, 2, "WR", 85, age=27, hit=3_000_000, end=2037)
    d = deal([pl(9300, 2, 1), pk(3, 1, 1, 2)])
    both = rivals(books=books(direction_a="CONTEND", direction_b="CONTEND", extra=[starter]))
    chk = ge.division_check(d, both)
    assert not chk["ok"] and "starter (OVR 84+)" in chk["detail"] and "in the race" in chk["detail"]
    # a HUNT rival (winning RETOOL) is in the race too
    hunt = rivals(books=books(direction_a="CONTEND", direction_b="RETOOL", extra=[starter]))
    hunt["wl"] = {1: (4, 0), 2: (3, 2)}
    assert hunt["ctx"][2]["direction"] == "RETOOL" and not ge.division_check(d, hunt)["ok"]
    # an OUT seller may still move him, at the 50% division tax
    seller_out = rivals(books=books(direction_a="CONTEND", direction_b="REBUILD", extra=[starter]))
    ok = ge.division_check(d, seller_out)
    assert ok["ok"] and "50%" in ok["detail"]
    # out of season the hard 84 line is not applied (the 88+ elite block still is)
    both["window"] = "OFFSEASON"
    assert ge.division_check(d, both)["ok"]


def test_unilateral_search_does_not_require_receiver_acceptance():
    """Team 2 privately overvalues its own X-Factor receiver (a 3x position bias): Team 1 still makes a legal
    ladder offer from its own valuation and public_seller_value, while the old bilateral pre-screen drops them."""
    star = make_player(STAR, 2, "WR", 82, age=30, hit=5_000_000, end=2036)
    star["dev"] = "Superstar X-Factor"
    b = books(direction_b="REBUILD", extra=[star])
    b["gm"][2]["position_bias"] = {"WR": 3.0}
    b = ge.finish_books(b)
    v = ge.Valuer(b, FITS)
    deals = ge.shaped_buy_deals(b, v, 1, ["WR"])
    cands = ge.evaluate_initiator(deals, b, v)
    assert cands and all(ge.legal(c["legality"]) for c in cands)
    assert any(x.get("player_id") == STAR for c in cands for x in c["assets"])
    assert not any(any(x.get("player_id") == STAR for x in c["assets"]) for c in ge.evaluate(deals, b, v))


def _opening_cands():
    return [
        dict(deal([pl(STAR, 2, 1), pk(4, 1, 1, 2)]), hash="firm1", da=400_000, db=200_000, la=5_000_000,
             lb=4_900_000, joint=200_000, legality={}, shape="RENTAL"),
        dict(deal([pl(STAR, 2, 1), pk(5, 1, 1, 2)]), hash="anchor1", da=1_500_000, db=-500_000, la=5_000_000,
             lb=4_000_000, joint=-500_000, legality={}, shape="RENTAL"),
        dict(deal([pl(STAR, 2, 1), pk(6, 1, 1, 2)]), hash="anchor2", da=2_400_000, db=-900_000, la=5_000_000,
             lb=3_500_000, joint=-900_000, legality={}, shape="RENTAL"),
        dict(deal([pl(STAR, 2, 1), pk(7, 1, 1, 2)]), hash="firm2", da=300_000, db=100_000, la=5_000_000,
             lb=4_950_000, joint=100_000, legality={}, shape="RENTAL"),
    ]


def test_personality_drives_opening_posture_and_package():
    import random
    aggressive = {"aggressiveness": 0.95, "sliders": {"confidence": 9, "drive": 8, "warmth": 2},
                  "traits": ["CAP_MIND"]}
    measured = {"aggressiveness": 0.10, "sliders": {"confidence": 3, "drive": 3, "warmth": 9},
                "traits": ["MEASURED"]}
    assert ge.opening_posture(aggressive) >= 0.85 and ge.opening_posture(measured) <= 0.10
    assert ge.opening_posture(aggressive, urgent=True) < ge.opening_posture(aggressive)
    cands = _opening_cands()
    picks = lambda persona: [ge.choose_opening(cands, persona, random.Random(s)) for s in range(300)]
    agg, calm = picks(aggressive), picks(measured)
    n_anchor = lambda ps: sum(p["opening_posture"] == "ANCHOR" for p in ps)
    assert n_anchor(agg) > n_anchor(calm) + 50
    mean_da = lambda ps: sum(p["da"] for p in ps) / len(ps)
    assert mean_da(agg) > mean_da(calm)                       # the shark opens cheaper, for more surplus
    assert all(1 <= len(p["opening_options"]) <= ge.OPTION_K and p["opening_options"][0]["posture"] == "FIRM"
               for p in agg)


def test_recheck_keeps_unilateral_proposed_offer_when_initiator_still_accepts():
    star = make_player(STAR, 2, "WR", 82, age=27, hit=2_000_000, end=2037)
    assets = [pl(STAR, 2, 1), pk(4, 1, 1, 2)]
    open_ = [{"id": 41, "status": "PROPOSED", "origin": "ENGINE", "team_a_id": 1, "team_b_id": 2,
              "trade_window": "IN_SEASON", "expires_week": 4, "assets": assets}]

    class Cur:
        def execute(self, q, a=None):
            pass

    b = books(direction_a="CONTEND", direction_b="CONTEND", extra=[star], open_=open_)
    v = ge.Valuer(b, FITS)
    ok, da, db, _, _ = ge.initiator_accepts(deal(assets), v, b)
    assert ok and da >= ge.threshold(b["ctx"][1], False, b["window"])
    assert db < ge.threshold(b["ctx"][2], False, b["window"]) and not ge.accepts(deal(assets), v, b)[0]
    assert ge.recheck_open(Cur(), b, valuer=v) == []            # the initiator stands behind it: kept
    # a deal the initiating GM himself would now refuse is still expired
    stacked = [make_player(9500 + k, 1, "WR", 90, hit=2_000_000, end=2037) for k in range(3)]
    heavy = make_player(STAR, 2, "WR", 82, age=27, hit=6_000_000, end=2037)
    b2 = books(direction_a="CONTEND", direction_b="CONTEND", extra=[heavy] + stacked, open_=open_)
    v2 = ge.Valuer(b2, FITS)
    assert not ge.initiator_accepts(deal(assets), v2, b2)[0]
    out = ge.recheck_open(Cur(), b2, valuer=v2)
    assert out and out[0][0] == 41 and out[0][1].startswith("no longer accepted: AAA surplus")


# --------------------------------------------- fact sheet stats loaders (§2.3) ----
class _TableCur:
    """.execute records the query; .fetchall returns the rows registered for a table substring."""

    def __init__(self, rows):
        self.rows, self.last, self.args = rows, "", None

    def execute(self, q, a=None):
        self.last, self.args = " ".join(q.split()), a

    def fetchall(self):
        for key, val in self.rows.items():
            if key in self.last:
                return val
        return []


def test_load_season_stats_merges_the_season_tables_keyed_by_player():
    cur = _TableCur({
        "FROM season_stats ": [(10, 0, 0, 0, 0, 0, 0, 0, 0, 72, 986, 7)],
        "FROM season_stat_defense": [(12, 88, Decimal("9.5"), 2)],
        "FROM season_stat_blocking": [(14, 3)],
        "FROM season_stat_kicking": [(15, 20, 22, 51, 40, 41)],
        "FROM season_stat_punting": [(16, 60, Decimal("44.2"), 20)],
        "FROM season_stat_general": [(10, 15), (12, 17), (17, 9)],
    })
    stats = ge.load_season_stats(cur, 2036)
    assert stats[10]["receptions"] == 72 and stats[10]["rec_yards"] == 986 and stats[10]["games"] == 15
    assert stats[12]["tackles"] == 88 and stats[12]["sacks"] == Decimal("9.5") and stats[12]["games"] == 17
    assert stats[14]["sacks_allowed"] == 3
    assert stats[15]["fgm"] == 20 and stats[15]["fga"] == 22 and stats[15]["fg_long"] == 51
    assert stats[16]["punts"] == 60 and stats[16]["average"] == Decimal("44.2")
    assert 17 not in stats                                       # only a games-played row: no stat row at all


class _GamesCur:
    def __init__(self, games):
        self.games, self.last, self.args = games, "", None

    def execute(self, q, a=None):
        self.last, self.args = " ".join(q.split()), a

    def fetchall(self):
        season, week = self.args
        return [g for g in self.games if g[0] < week]


def test_load_team_form_reads_only_completed_games_before_the_week():
    games = [(1, 1, 2, 24, 17), (2, 2, 1, 20, 10), (3, 1, 2, 30, 7), (4, 1, 2, 27, 20),
             (5, 1, 2, 99, 0)]                                  # week 5 is at the query week: never read
    cur = _GamesCur(games)
    form = ge.load_team_form(cur, 2036, 5)
    assert "week < %s" in cur.last and cur.args == (2036, 5)
    assert form[1]["last3"] == ["W 27-20", "W 30-7", "L 10-20"] and form[1]["streak"] == "W2"
    assert form[2]["last3"] == ["L 20-27", "L 7-30", "W 20-10"] and form[2]["streak"] == "L2"


class _RecentCur:
    def __init__(self, meta, abbrs, off, deff):
        self.meta, self.abbrs, self.off, self.deff = meta, abbrs, off, deff
        self.last, self.args = "", None

    def execute(self, q, a=None):
        self.last, self.args = " ".join(q.split()), a

    def fetchall(self):
        q = self.last
        if "FROM player_seasons" in q:
            return [m for m in self.meta if m[0] in set(self.args[1])]
        if "FROM teams" in q:
            return self.abbrs
        if "FROM player_stats" in q:
            wanted, week = set(self.args[0]), self.args[2]
            return [g for g in self.off if g[0] in wanted and g[11] < week]
        if "FROM game_stat_defense" in q:
            wanted, week = set(self.args[0]), self.args[2]
            return [g for g in self.deff if g[0] in wanted and g[4] < week]
        return []


def test_recent_form_returns_at_most_three_games_before_the_week():
    meta = [(10, "WR", 1), (12, "MIKE", 1)]
    abbrs = [(1, "AAA"), (2, "BBB")]
    off = [(10, 0, 0, 0, 0, 0, 0, 0, 6, 88, 1, 2, 1, 2, 100),      # week 2 home: 6-88-1
           (10, 0, 0, 0, 0, 0, 0, 0, 4, 60, 0, 3, 2, 1, 101),      # week 3 away: 4-60-0
           (10, 0, 0, 0, 0, 0, 0, 0, 9, 120, 2, 4, 1, 2, 102),     # week 4 home: 9-120-2
           (10, 0, 0, 0, 0, 0, 0, 0, 50, 500, 5, 5, 1, 2, 103)]    # week 5: at the query week
    deff = [(12, 8, Decimal("1.5"), 1, 2, 1, 2, 200), (12, 6, 0, 0, 4, 1, 2, 201),
            (12, 99, 0, 0, 5, 1, 2, 202)]
    out = ge.recent_form(_RecentCur(meta, abbrs, off, deff), [10, 12], 2036, 5)
    assert out[10] == ["9-120-2 vs BBB", "4-60-0 @ BBB", "6-88-1 vs BBB"]
    assert out[12] == ["6 tkl, 0 sacks, 0 INT vs BBB", "8 tkl, 1.5 sacks, 1 INT vs BBB"]
    # games at or after the week never make a line
    assert not any("500" in line or "99 tkl" in line for lines in out.values() for line in lines)


def test_read_books_carries_season_stats_form_and_each_gms_card(monkeypatch):
    class Cur:
        def __init__(self):
            self.last, self.args = "", None

        def execute(self, q, a=None):
            self.last, self.args = " ".join(q.split()), a

        def fetchone(self):
            return (0, 0, None) if "count(*) FILTER" in self.last else (0,)

        def fetchall(self):
            q = self.last
            if "FROM teams WHERE abbreviation" in q:
                return [(1, "CAR", "Carolina", "Panthers", "NFC", "South"),
                        (2, "NO", "New Orleans", "Saints", "NFC", "South")]
            if "FROM gm_profiles g LEFT JOIN" in q:
                return [(1, 11, "Ann A", 0.6, 0.5, 1.0, 0.0, {}, "", False, True),
                        (2, 22, "Bob B", 0.6, 0.5, 1.0, 0.0, {}, "", False, True)]
            if "SELECT team_id, voice_card, voice_card_source FROM gm_profiles" in q:
                return [(1, {"register": "blunt"}, "AUTHORED"), (2, None, None)]
            if "FROM team_seasons" in q:
                return [(1, 3, 0), (2, 1, 2)]
            return []

    monkeypatch.setattr("newsroom.personas.persona_tables_exist", lambda cur: False)
    monkeypatch.setattr(ge.tv, "read_players", lambda cur, season: {})
    monkeypatch.setattr("engines.gm_direction.read_injuries", lambda *a, **k: {})
    monkeypatch.setattr(ge, "read_cap", lambda *a, **k: {})
    monkeypatch.setattr(ge, "read_proposals", lambda *a, **k: [])
    monkeypatch.setattr(ge, "apply_team_control", lambda cur, books: books)
    monkeypatch.setattr(ge, "load_season_stats", lambda cur, season: {10: {"receptions": 72}})
    monkeypatch.setattr(ge, "load_team_form",
                        lambda cur, season, week: {1: {"last3": ["W 24-17"], "streak": "W1"}})
    b = ge.read_books(Cur(), SEASON, 5)
    assert b["season_stats"] == {10: {"receptions": 72}}
    assert b["form"] == {1: {"last3": ["W 24-17"], "streak": "W1"}}
    assert b["gm"][1]["voice_card"] == {"register": "blunt"}
    assert b["gm"][1]["voice_card_source"] == "AUTHORED"
    assert b["gm"][2]["voice_card"] is None and b["gm"][2]["voice_card_source"] is None


# ------------------------------------- load order (M-0962 F1: the replay was row-order dependent) ----
class _BlockCur:
    """A scripted cursor that keeps each block in the physical order it was handed and only sorts when the SQL
    asks for an order — what Postgres does when a query has no ORDER BY. `blocks` is
    [(needle, heap rows, ordering marker, key)]: the marker is the ORDER BY text the load site must name."""

    def __init__(self, blocks):
        self.blocks, self.last = blocks, ""

    def execute(self, q, a=None):
        self.last = " ".join(q.split())

    def fetchone(self):
        if "count(*) FILTER" in self.last:
            return (0, 0, None)
        return (False,) if "to_regclass" in self.last else (0,)

    def fetchall(self):
        for needle, rows, marker, key in self.blocks:
            if needle in self.last:
                return sorted(rows, key=key) if marker in self.last else list(rows)
        return []


def test_read_books_orders_teams_and_gms_by_identity_whatever_the_row_order(monkeypatch):
    """M-0962 F1: the books' dicts take their order from these SELECTs, and the search walks them in that order
    (initiator_order, the `for buyer in b["teams"]` loops, read_players' roster lists). Two cursors holding the same
    rows in different physical orders must give the same lists, so the loader asks for the primary key's order."""
    teams = [(1, "AAA", "A", "A", "NFC", "E"), (2, "BBB", "B", "B", "NFC", "E"), (3, "CCC", "C", "C", "AFC", "W")]
    gms = [(1, 11, "Ann A", 0.6, 0.5, 1.0, 0.0, {}, "", False, True),
           (2, 22, "Bob B", 0.6, 0.5, 1.0, 0.0, {}, "", False, True),
           (3, 33, "Cy C", 0.6, 0.5, 1.0, 0.0, {}, "", False, True)]

    def loaded(heap_teams, heap_gms):
        seen = {}

        def capture(cur, books):
            seen["teams"], seen["gm"] = list(books["teams"]), list(books["gm"])
            return books

        monkeypatch.setattr(ge, "apply_team_control", capture)
        monkeypatch.setattr("newsroom.personas.persona_tables_exist", lambda cur: False)
        monkeypatch.setattr(ge.tv, "read_players", lambda cur, season: {})
        monkeypatch.setattr("engines.gm_direction.read_injuries", lambda *a, **k: {})
        monkeypatch.setattr(ge, "read_cap", lambda *a, **k: {})
        monkeypatch.setattr(ge, "read_proposals", lambda *a, **k: [])
        monkeypatch.setattr(ge, "load_season_stats", lambda cur, season: {})
        monkeypatch.setattr(ge, "load_team_form", lambda cur, season, week: {})
        cur = _BlockCur([("FROM teams", heap_teams, "ORDER BY id", lambda r: r[0]),
                         ("FROM gm_profiles g LEFT JOIN", heap_gms, "ORDER BY g.team_id", lambda r: r[0])])
        ge.read_books(cur, SEASON, WEEK)
        return seen

    forward = loaded(teams, gms)
    backward = loaded(list(reversed(teams)), list(reversed(gms)))
    assert forward == backward == {"teams": [1, 2, 3], "gm": [1, 2, 3]}


def test_read_players_orders_the_roster_by_player_id_whatever_the_row_order():
    """M-0962 F1: read_players' dict order becomes each team's roster list, and every roster walk in the search
    (sell_deals, shaped_sell_deals) breaks value ties by it. The same rows in another physical order must not move
    a player up or down the list."""
    heap = [(3, 1, "QB", 80, 27, "Normal", 5, "Cee", "Cee C"),
            (1, 1, "WR", 80, 27, "Normal", 5, "Aye", "Aye A"),
            (2, 1, "CB", 80, 27, "Normal", 5, "Bee", "Bee B")]
    blocks = [("FROM player_seasons ps JOIN players p", heap, "ORDER BY ps.player_id", lambda r: r[0]),
              ("FROM player_contracts c", [], "", lambda r: r[0])]
    assert list(tv.read_players(_BlockCur(blocks), SEASON)) == [1, 2, 3]
    reversed_blocks = [(blocks[0][0], list(reversed(heap)), blocks[0][2], blocks[0][3]), blocks[1]]
    assert list(tv.read_players(_BlockCur(reversed_blocks), SEASON)) == [1, 2, 3]


def test_read_league_orders_each_roster_by_player_id_whatever_the_row_order():
    """M-0962 F1: gm_direction.read_league's roster lists feed positional_needs and the surplus lists the direction
    write stores, so two physical orders of the same player rows must not change a team's list."""
    from engines import gm_direction as gd
    heap = [(3, 1, "QB", 80, 27, "Normal", 5), (1, 1, "WR", 80, 27, "Normal", 5),
            (2, 1, "CB", 80, 27, "Normal", 5)]
    blocks = [("FROM team_seasons s JOIN teams t", [], "", lambda r: r[0]),
              ("FROM player_seasons WHERE season", heap, "ORDER BY player_id", lambda r: r[0])]

    def loaded(rows):
        league = gd.read_league(_BlockCur([blocks[0], (blocks[1][0], rows, blocks[1][2], blocks[1][3])]), SEASON, 5)
        return [p["id"] for p in league["roster"][1]]

    assert loaded(heap) == loaded(list(reversed(heap))) == [1, 2, 3]


# ------------------------------------------------- P3-08 trade-flow measurement ----
def _trade_flow_2036():
    import json
    from pathlib import Path
    path = Path(__file__).parent / "fixtures" / "trade_flow_2036_weeks4_8.json"
    return json.loads(path.read_text())


def test_talk_stall_is_the_measured_2036_breakdown_share():
    """TALK_STALL is a measurement, not an assumption (P3-08): the 2036 weeks 4-8 replay on a scratch clone of
    madden_2036 produced 15 STALLED of 25 CPU talks (60.0%) once the books and rosters load in identity order
    (`a9ba5a1e`/`d6ce55fd`; audit-q3 M-0962 showed the old 64.0% receipt was one physical layout). JR set the
    constant from that re-measured receipt, so the test pins the fixture and the constant together: the two move
    in one piece, and a constant left behind fails here."""
    m = _trade_flow_2036()
    assert m["talks"] == 25 and m["outcomes"]["AGREED"] == 10 and m["outcomes"]["STALLED"] == 15
    assert m["breakdown_share"] == 0.6
    assert ge.TALK_STALL == 0.6, f"TALK_STALL is {ge.TALK_STALL}, not the measured 0.60"   # JR's call, M-1001


def test_pacing_model_lands_in_the_real_band_at_the_measured_breakdown():
    """With the measured breakdown the planner agrees with the replay (10 executed, 11.0 predicted) and a full
    season sits inside the real 5-21 band; the old 0.25 assumption over-predicted the window by ~60%."""
    m = _trade_flow_2036()
    window = ge.simulate_season(seasons=500, first_week=4, talk_stall=m["breakdown_share"])
    assert abs(window - 1.5 * m["executed"]) <= 3                # 1.5x of the 20-target replay (10)
    season = ge.simulate_season(seasons=500, first_week=1, talk_stall=m["breakdown_share"])
    assert 7.5 <= season <= 31.5                                 # 1.5x of A4/A5 band (5-21)
    old = ge.simulate_season(seasons=500, first_week=4, talk_stall=0.25)
    assert old > 1.5 * m["executed"] + 3


def test_the_default_pacing_model_uses_the_retained_planner_setting():
    """`--simulate-season` without --talk-stall must use the planner's retained TALK_STALL (0.60, the measured 2036
    share JR set it to), not a stale default."""
    from contextlib import redirect_stdout
    import io
    buf = io.StringIO()
    with redirect_stdout(buf):
        ge.main(["--simulate-season", "--seasons", "500", "--first-week", "4"])
    line = buf.getvalue().splitlines()[0]
    assert "talk stall 0.60" in line


def test_the_fixture_is_the_tools_raw_report():
    """The fixture is the `--json` output, not a hand-trimmed copy (audit-p3-trade E7): every report field, the
    per-week budget and the cleared count are present, and `requested` sits beside the sourced talk count."""
    m = _trade_flow_2036()
    assert {"season", "cleared_proposals", "weeks", "talks", "outcomes", "breakdown_share", "openings", "turns",
            "message_lines", "counters", "counters_per_talk", "leaks", "executed", "decided",
            "executed_share"} <= set(m)
    assert m["weeks"][0]["budget"]["new"] == m["weeks"][0]["requested"]
    assert [w["new"] for w in m["weeks"]] == [1, 2, 4, 8, 10]      # talks sourced, not rep["proposals"]
    assert [w["requested"] for w in m["weeks"]] == [1, 2, 4, 8, 14]


def test_the_measured_writer_fallback_share_is_under_the_plan_target():
    """The writer's TEMPLATE share is measured, not assumed (P3-08): 55 LLM / 6 TEMPLATE lines on the re-measured
    replay, 9.8%, under GM_TALK_VOICE_PLAN's 10% target."""
    m = _trade_flow_2036()
    lines = m["message_lines"]
    assert lines["LLM"] + lines["TEMPLATE"] == m["turns"] == 61
    assert lines["LLM"] == 55 and lines["TEMPLATE"] == 6
    assert lines["template_share"] == 0.098 and lines["template_share"] <= 0.10


def test_the_measured_leak_draw_includes_the_stalled_stage():
    """The REJECT stall's terminal draw is part of the receipt (audit-p3-trade F1): the pin's replay drew no
    STALLED-stage leak at all, this one draws the stage, and the total is the 5 in the re-measured fixture
    (OPENED 1 / CLOSE 1 / STALLED 3 in the replay's own rows)."""
    m = _trade_flow_2036()
    assert m["leaks"] == 5
    # 15 of the 15 stalls end on a REJECT; the stage is seed-dependent, so the count is the observable
    assert m["outcomes"]["STALLED"] == 15 and m["outcomes"]["AGREED"] == 10


def test_cap_mind_persona_target_weight_passes_accrued_for_ls():
    """gm_trade_engine:1478 (M-3448): CAP_MIND compares cap_hit_now against tv.worth(..., accrued=).
    A 10-year LS at $1.30M is a bargain against the veteran minimum (~$1.35M+) only when accrued is passed."""
    import pytest
    from engines import contracts_engine as ce, trade_value as tv
    vet_min = ce.minimum_salary(10)
    assert vet_min > ce.minimum_salary(0)
    ls = make_player(999, 2, "LS", 70, age=33, hit=int(vet_min * 0.7))
    ls["yoe"] = 10
    b = {"gm": {1: {"traits": ["CAP_MIND"]}}, "fits": {"market": tv.fit_market([])}}
    w_cap = ge.persona_target_weight(b, 1, ls, 2036, mode="BUY")
    w_base = ge.target_weight(ls, 2036)
    assert w_cap == pytest.approx(w_base * 1.15)



# ------------------- M-4474 item 7: the tuning walk's DRAFT_DAY channel (JR 2026-12-11)
def draft_day_books(user_controlled=False):
    return {"season": 2036, "week": 24, "window": "DRAFT_DAY",
            "teams": {1: {"abbr": "AAA"}, 2: {"abbr": "BBB"}},
            "gm": {1: {"user_controlled": user_controlled}, 2: {"user_controlled": False}},
            "players": {}, "picks": {(2037, 1, 1): 1}, "slots": {}, "on_clock": None, "open": [],
            "executed": set(), "decided": set()}


def run_one_draft_day(monkeypatch, books, auto_approve_cpu):
    """run_draft_day with every DB reader and the valuation search stubbed: returns what store got."""
    stored = {}
    monkeypatch.setattr(ge, "read_proposals", lambda cur, season, statuses=None, ids=None: [])
    monkeypatch.setattr(ge, "expire_stale", lambda *a, **k: [])
    monkeypatch.setattr(ge, "read_books", lambda cur, season, week, window="IN_SEASON", stage=None: books)
    monkeypatch.setattr(ge, "finish_books", lambda b: b)
    monkeypatch.setattr(ge, "eligible_team", lambda b, tid: True)
    monkeypatch.setattr(ge, "draft_day_p", lambda *a, **k: 1.0)
    monkeypatch.setattr(ge.tv, "fits_from_db", lambda cur, season: None)
    monkeypatch.setattr(ge, "Valuer", lambda b, fits: type("V", (), {"value": lambda self, x, t: 2.0 if t == 2 else 1.0})())
    deal = {"a": 1, "b": 2, "assets": [{"type": "PICK", "pick": (2037, 1, 2), "from": 2, "to": 1}]}
    monkeypatch.setattr(ge, "packages", lambda *a, **k: [deal])
    monkeypatch.setattr(ge, "evaluate", lambda deals, b, v: list(deals))
    monkeypatch.setattr(ge, "choose", lambda cands, rng: cands[0])
    monkeypatch.setattr(ge, "rationale_for", lambda b, d, llm: {})
    monkeypatch.setattr(ge, "llm_flags", lambda rat: [])
    monkeypatch.setattr(ge, "steps_text", lambda b, d: "")
    monkeypatch.setattr(ge, "cap_effects", lambda d, b: {})
    monkeypatch.setattr(ge, "print_proposal", lambda *a, **k: None)
    monkeypatch.setattr(ge, "abbr", lambda b, tid: b["teams"][tid]["abbr"])

    def fake_store(cur, b, d, valuer, rat, flags=(), origin="ENGINE", status="PROPOSED", trigger=None,
                   executed_as=None):
        stored.update(status=status, flags=list(flags), trigger=trigger)
        return 7
    monkeypatch.setattr(ge, "store", fake_store)
    rep = ge.run_draft_day(object(), 2036, {"draft_season": 2037, "round": 1, "original_team_id": 1,
                                            "overall_pick": 5},
                           log=lambda *a, **k: None, auto_approve_cpu=auto_approve_cpu)
    return stored, rep


def test_a_tuning_draft_day_cpu_deal_is_approved_and_a_live_one_stays_proposed(monkeypatch):
    """The live draft room's advisory PROPOSED proposal is unchanged; the tuning walk's automatic
    mode stores a CPU-to-CPU deal APPROVED with `auto_approved`, the flag the league office writes
    and decision_compare counts in A4.offseason."""
    stored, rep = run_one_draft_day(monkeypatch, draft_day_books(), auto_approve_cpu=True)
    assert stored["status"] == "APPROVED" and "auto_approved" in stored["flags"]
    assert stored["trigger"] == "DRAFT" and rep["proposals"][0]["id"] == 7

    stored, _ = run_one_draft_day(monkeypatch, draft_day_books(), auto_approve_cpu=False)
    assert stored["status"] == "PROPOSED" and "auto_approved" not in stored["flags"]

    # a user-controlled team on either side stays advisory even in the tuning walk
    stored, _ = run_one_draft_day(monkeypatch, draft_day_books(user_controlled=True), auto_approve_cpu=True)
    assert stored["status"] == "PROPOSED"


def test_draft_day_status_never_auto_approves_a_user_deal():
    assert ge.draft_day_status(draft_day_books(), {"a": 1, "b": 2}, True) == (
        "APPROVED", ["auto_approved", "tuning:draft-day"])
    assert ge.draft_day_status(draft_day_books(), {"a": 1, "b": 2}, False) == ("PROPOSED", [])
    assert ge.draft_day_status(draft_day_books(user_controlled=True), {"a": 1, "b": 2}, True) == (
        "PROPOSED", [])


# ------------------------------------ offseason construction (A4 §5, M-4658) ----
def offseason_books(**kw):
    """The synthetic two-team books at an offseason stop: week 24, stage 1, value season 2037, and a veteran WR on
    team 2 whose contract runs into the value season (an expiring deal has no 2037 cap hit)."""
    star = make_player(STAR, 2, "WR", 82, age=30, hit=5_000_000, end=2038)
    b = books(extra=[star] + kw.pop("extra", []), **kw)
    b["window"], b["week"], b["stage"] = "OFFSEASON", ge.OFFSEASON_WEEK, 1
    b["value_season"] = SEASON + 1
    b["tuning"] = True                      # the construction dispatches on a tuning database (M-4666 Q1)
    return ge.finish_books(b)


def _buy_core():
    return [{"type": "PLAYER", "player_id": STAR, "from": 2, "to": 1}]


def _deal_digest(deals):
    """A stable digest of a deal list (teams + each asset's kind/id/pick, order-free inside a package)."""
    import hashlib
    import json
    rows = sorted(json.dumps([d["a"], d["b"], sorted(
        (x["type"], str(x.get("player_id", "")), str(x.get("pick", ""))) for x in d["assets"])]) for d in deals)
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16]


def test_offseason_construction_emits_only_legal_packages_and_is_deterministic():
    """A4 §5.4: the construction emits only packages whose post-deal cap both sides, fairness band, roster/slot
    counts and own-pick depth already hold, and the same books build the same packages."""
    b = offseason_books()
    v = ge.Valuer(b, FITS)
    built = ge.constructed_packages(b, v, 1, 2, _buy_core(), "NEED")
    assert built and len(built) <= ge.PER_CORE_KEEP
    for d in built:
        assert (d["a"], d["b"]) == (1, 2) and len(d["assets"]) <= ge.MAX_ASSETS
        checks = ge.check_legality(d, b, v)
        assert ge.legal(checks), checks
    assert ge.constructed_packages(b, v, 1, 2, _buy_core(), "NEED") == built          # deterministic
    assert ge.CONSTRUCT_COMBOS == 3 and ge.PER_CORE_KEEP == 4                          # JR 2026-12-11, M-4657


def test_offseason_construction_is_small_and_fully_legal_against_the_lottery():
    """The parent's enumerator on the same walk emits thousands of packages and ~0.5% are legal; the construction
    emits a handful and every one is legal (A4 §5.4: 2.4% -> 100%)."""
    off = offseason_books()
    v_off = ge.Valuer(off, FITS)
    built = ge.buy_deals(off, v_off, 1)                        # dispatches to the construction
    in_b = books(extra=[make_player(STAR, 2, "WR", 82, age=30, hit=5_000_000, end=2036)])
    v_in = ge.Valuer(in_b, FITS)
    lottery = ge.buy_deals(in_b, v_in, 1)                      # the parent's enumerator
    assert built and len(built) * 100 < len(lottery)
    assert all(ge.legal(ge.check_legality(d, off, v_off)) for d in built)
    legal_share = sum(1 for d in lottery if ge.legal(ge.check_legality(d, in_b, v_in))) / len(lottery)
    assert legal_share < 0.05


def test_an_offseason_sale_makes_the_buyer_pay():
    """M-4664 F1: every offseason SELL package carries an asset from the buyer (`d["b"]`). The old call built the
    return from the seller's side, so the seller added his own players and pick to the veteran he was sending and
    the buyer paid nothing. The seller still initiates the deal (`d["a"]`)."""
    b = offseason_books()
    v = ge.Valuer(b, FITS)
    deals = ge.sell_deals(b, v, 2)
    assert deals
    for d in deals:
        assert (d["a"], d["b"]) == (2, 1)                      # the seller initiated the sale
        assert any(x["from"] == d["b"] for x in d["assets"]), d["assets"]
        assert ge.legal(ge.check_legality(d, b, v))


def _low_value_books(ovr, age, hit, end):
    b = books(extra=[make_player(STAR, 2, "WR", ovr, age=age, hit=hit, end=end)])
    b["window"], b["week"], b["stage"] = "OFFSEASON", ge.OFFSEASON_WEEK, 1
    b["value_season"], b["tuning"] = SEASON + 1, True
    return ge.finish_books(b)


@pytest.mark.parametrize("side", ["BUY", "SELL"])
@pytest.mark.parametrize("star", [(79, 32, 5_000_000, 2039), (76, 30, 5_000_000, 2038), (86, 33, 9_000_000, 2039)])
def test_every_constructed_package_sends_something_each_way(side, star):
    """M-4675 F1-R1: `constructed_packages` starts at n = 0, so an empty return was a candidate and the $4M
    fairness floor passed it in `_construction_gap` and `check_legality` — one executed on a real clone (proposal
    240, a player for nothing). A package whose payer sends nothing is dropped before the PER_CORE_KEEP cut, so
    the core keeps its four slots."""
    b = _low_value_books(*star)
    v = ge.Valuer(b, FITS)
    core = {"type": "PLAYER", "player_id": STAR, "from": 2, "to": 1}
    built = ge.constructed_packages(b, v, 1, 2, [core], side, rank_tid=2 if side == "SELL" else None)
    deals = ge.buy_deals(b, v, 1) if side == "BUY" else ge.sell_deals(b, v, 2)
    assert len(built) == ge.PER_CORE_KEEP           # dropped before the keep-4 cut, so a slot isn't lost
    for d in built + deals:
        assert {x["from"] for x in d["assets"]} == {1, 2}, d["assets"]


def test_a_pick_only_payment_still_survives_the_two_sided_guard():
    """M-4675 acceptance 2: the guard must not start the loop at n = 1 and lose a valid pick-only payment. This
    veteran's best payment is one pick from team 1 with no return player."""
    b = _low_value_books(78, 28, 5_000_000, 2037)
    v = ge.Valuer(b, FITS)
    core = {"type": "PLAYER", "player_id": STAR, "from": 2, "to": 1}
    built = ge.constructed_packages(b, v, 1, 2, [core], "NEED")
    assert any(len(d["assets"]) == 2 and any(x["type"] == "PICK" and x["from"] == 1 for x in d["assets"])
               for d in built), built


def test_the_acceptance_bar_is_widened_only_on_a_tuning_offseason():
    """M-4680 item 3: the offseason acceptance bar is θ_T x OFFSEASON_TUNE_THETA_SCALE on a tuning database. The
    live league and the in-season and DRAFT_DAY windows keep the parent bar exactly (the gate fails closed)."""
    ctx = {"direction": "RETOOL", "aggressiveness": 0.6, "risk_appetite": 0.5}
    parent = ge.THETA * 0.4
    assert ge.OFFSEASON_TUNE_THETA_SCALE < 1.0
    assert ge.threshold(ctx, False, "OFFSEASON", True) == ge.THETA * ge.OFFSEASON_TUNE_THETA_SCALE * 0.4
    assert ge.threshold(ctx, False, "OFFSEASON", False) == parent
    assert ge.threshold(ctx, False, "OFFSEASON") == parent                   # the default is the live bar
    assert ge.threshold(ctx, False, "IN_SEASON", True) == ge.THETA_SHAPED * 0.4
    assert ge.threshold(ctx, False, "DRAFT_DAY", True) == parent
    contend = {"direction": "CONTEND", "aggressiveness": 0.6, "risk_appetite": 0.5}
    assert ge.threshold(contend, True, "OFFSEASON", True) == -ge.URGENT_OVERPAY * 0.5   # the urgent rule is untouched


def test_the_widened_offseason_bar_admits_a_marginal_opening_only_on_a_tuning_database(monkeypatch):
    """The same deal — a small positive initiator surplus below the parent's θ_T — passes `evaluate_initiator`'s
    initiator bar on a tuning offseason and is refused on a live one; the bar is the same θ_T the receiver's floor
    uses (gm_negotiation.gm_floor below)."""
    from engines import gm_negotiation as gn
    tuned, live = offseason_books(), offseason_books()
    live["tuning"] = False
    d = deal([pl(STAR, 2, 1), pk(4, 1, 1, 2)], a=1, b=2)
    monkeypatch.setattr(ge, "deltas", lambda deal, v: (300_000, 300_000, 1, 1))
    assert ge.initiator_accepts(d, None, tuned)[0] is True          # $0.3M clears the widened bar
    assert ge.initiator_accepts(d, None, live)[0] is False          # $0.3M is below the parent's $0.6M
    assert gn.gm_floor(tuned, d, 2, 0) == ge.threshold(tuned["ctx"][2], False, "OFFSEASON", True)
    assert gn.gm_floor(tuned, d, 2, 0) < gn.gm_floor(live, d, 2, 0)


def test_the_offseason_construction_is_tuning_gated():
    """M-4666 Q1 (conservative default): the construction dispatches on a tuning database only; a live database's
    offseason keeps the parent's exhaustive `packages()` search, as the spec says."""
    tuned = offseason_books()
    v_tuned = ge.Valuer(tuned, FITS)
    live = offseason_books()
    live["tuning"] = False
    v_live = ge.Valuer(live, FITS)
    built, searched = ge.buy_deals(tuned, v_tuned, 1), ge.buy_deals(live, v_live, 1)
    assert built and len(built) <= ge.PER_CORE_KEEP * ge.TOP_TARGETS
    assert len(searched) > 1_000                         # the parent enumerator, unchanged live
    tuned_sell, live_sell = ge.sell_deals(tuned, v_tuned, 2), ge.sell_deals(live, v_live, 2)
    assert tuned_sell and len(live_sell) > 1_000
    assert all(any(x["from"] == d["b"] for x in d["assets"]) for d in tuned_sell)
    assert all(any(x["from"] == d["b"] for x in d["assets"]) for d in live_sell)   # the parent already did


def test_the_in_season_search_is_the_parents_lottery_digest_unchanged():
    """The in-season and DRAFT_DAY paths are byte-identical to 4a4698f6: the same enumeration, the same digest
    (measured on both trees). This is the guardrail, not the new behaviour — it is green on the parent too."""
    b = books(extra=[make_player(STAR, 2, "WR", 82, age=30, hit=5_000_000, end=2036)])
    v = ge.Valuer(b, FITS)
    buy, sell = ge.buy_deals(b, v, 1), ge.sell_deals(b, v, 2)
    assert len(buy) == len(sell) == 2668
    assert _deal_digest(buy) == "d87312a48489d4b7" and _deal_digest(sell) == "6adde9b2422567d3"


def test_constructed_packages_still_meet_the_initiator_bar_and_the_talk_layer(monkeypatch):
    """The construction never executes anything: every package it builds is handed to `evaluate_initiator`, whose
    θ_T bar and full `check_legality` and then `gm_talks` still decide (A4 §5: the acceptance layer is preserved)."""
    b = offseason_books()
    v = ge.Valuer(b, FITS)
    built = ge.constructed_packages(b, v, 1, 2, _buy_core(), "NEED")
    assert built
    searched = ge.buy_deals(b, v, 1)                     # the offseason search dispatches to the construction
    assert {ge.deal_hash(d["a"], d["b"], d["assets"]) for d in built} <= \
        {ge.deal_hash(d["a"], d["b"], d["assets"]) for d in searched}
    seen = []

    def refuse(d, valuer, books):
        seen.append(d)
        return False, 0, 0, 0, 0

    monkeypatch.setattr(ge, "initiator_accepts", refuse)
    assert ge.evaluate_initiator(built, b, v) == []
    assert len(seen) == len(built)                  # the bar saw every constructed package; none bypassed it
    assert ge.TALK_STALL == 0.60                    # the measured stall share is untouched


def test_the_offseason_run_constructs_its_packages_and_still_stalls(monkeypatch):
    """run_week on an offseason stop searches with the construction, hands the pick to gm_talks, and a stall is
    reported as a stall with no store and no execution (the defect 'everything executes' must not occur)."""
    import engines.gm_direction as gd
    import engines.gm_talks as gt
    b = offseason_books()
    calls = []

    class Cur(TuningCursor):
        rowcount = 0

        def __init__(self, dbname="madden_tune_b211"):
            super().__init__(dbname)

        def execute(self, *a, **k):
            pass

        def fetchone(self):
            return (0,)

        def fetchall(self):
            return []

    monkeypatch.setattr(ge, "read_proposals", lambda *a, **k: [])
    monkeypatch.setattr(ge, "expire_stale", lambda *a, **k: [])
    monkeypatch.setattr(ge, "read_books", lambda *a, **k: b)
    monkeypatch.setattr(ge, "recheck_open", lambda *a, **k: [])
    monkeypatch.setattr(ge, "injury_triggers", lambda books: {})
    monkeypatch.setattr(ge, "initiator_order", lambda books, rng: ([1], []))
    monkeypatch.setattr(ge, "store", lambda *a, **k: calls.append(("store", a)) or 1)
    monkeypatch.setattr(ge, "run_budget", lambda *a, **k: ({"n": 1, "target": 60, "executed": 0, "e_w": 8.6,
                                                           "p_exec": 0.6}, 24))
    monkeypatch.setattr(ge.tv, "fits_from_db", lambda cur, season: FITS)
    monkeypatch.setattr(gd, "read_league", lambda *a, **k: {})
    monkeypatch.setattr(gd, "compute", lambda rows, week: {})
    monkeypatch.setattr(gd, "write", lambda *a, **k: None)
    monkeypatch.setattr(gt, "resume_talks", lambda *a, **k: {"talks": [], "agreed": [], "stalled": [], "teams": set()})

    def stall(cur, books, valuer, deals, rng, llm, log=None):
        calls.append(("talk", list(deals)))
        return {"talks": [{"id": 9, "status": "STALLED"}], "agreed": [], "stalled": [9], "teams": {1, 2}}

    monkeypatch.setattr(gt, "run_talks", stall)
    real = ge.constructed_packages
    monkeypatch.setattr(ge, "constructed_packages", lambda *a, **k: calls.append(("built",)) or real(*a, **k))
    rep = ge.run_week(Cur(), SEASON, ge.OFFSEASON_WEEK, stage=1, log=lambda m: None)
    talked = [entry[1] for entry in calls if entry[0] == "talk"]
    assert any(entry[0] == "built" for entry in calls) and talked and talked[0]   # construction fed the talk layer
    assert rep["talks"]["stalled"] == [9] and rep["talks"]["agreed"] == []
    assert not [1 for entry in calls if entry[0] == "store"]       # a stalled talk stores nothing
    # M-4666 Q1: a live-named connection keeps the parent's enumerator, so the construction never runs there
    calls.clear()
    ge.run_week(Cur("madden_mu2026"), SEASON, ge.OFFSEASON_WEEK, stage=1, log=lambda m: None)
    assert not [1 for entry in calls if entry[0] == "built"]


def test_run_stage_passes_reads_the_cursor(monkeypatch):
    """M-4656 N-1: one pass live, OFFSEASON_PASSES on a tuning database, and `replace` only on pass 1."""
    calls = []

    def fake(cur, season, week, **kw):
        calls.append((kw.get("stage"), kw.get("pass_no"), kw.get("replace")))
        return {"proposals": [], "expired": [], "rechecked": [], "talks": {}}

    monkeypatch.setattr(ge, "run_week", fake)
    live = ge.run_stage_passes(TuningCursor("madden_mu2026"), 2029, 3, replace=True, log=lambda *a: None)
    assert len(live) == 1 and calls == [(3, 1, True)]
    calls.clear()
    tuned = ge.run_stage_passes(TuningCursor(), 2029, 3, replace=True, log=lambda *a: None)
    assert len(tuned) == ge.OFFSEASON_PASSES
    assert calls == [(3, p, p == 1) for p in range(1, ge.OFFSEASON_PASSES + 1)]


def test_the_manual_next_stage_button_runs_the_whole_pass_budget(monkeypatch):
    """M-4656 N-1: the #debug #Next offseason stage# button (pipeline.weekly_engines.step_gm(next_stage=True)) runs a
    tuning stage's passes 1..6 instead of one, and the live league still runs one."""
    import pipeline.weekly_engines as wc
    runs = []

    class Cur(TuningCursor):
        rowcount = 0

        def __init__(self, dbname):
            super().__init__(dbname)

        def execute(self, q, a=None):
            pass

        def fetchone(self):
            return (True,)

    class Conn:
        def __init__(self, dbname):
            self.dbname = dbname

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return Cur(self.dbname)

        def commit(self):
            pass

    db = {"name": "madden_tune_b211"}
    monkeypatch.setattr("psycopg.connect", lambda *a, **k: Conn(db["name"]))
    monkeypatch.setattr("engines.gm_llm.make_llm", lambda *a, **k: None)
    monkeypatch.setattr(wc, "log", lambda m: None)
    monkeypatch.setattr(wc, "notify", lambda *a, **k: None)
    monkeypatch.setattr(ge, "run_week", lambda cur, season, week, **kw: runs.append((kw["stage"], kw["pass_no"]))
                        or {"proposals": [], "expired": [], "rechecked": []})
    monkeypatch.setattr(ge, "league_window", lambda cur: (2036, ge.OFFSEASON_WEEK, "OFFSEASON"))
    monkeypatch.setattr(ge, "read_stage", lambda cur, season: 2)
    wc.step_gm(2036, next_stage=True)
    assert runs == [(3, p) for p in range(1, ge.OFFSEASON_PASSES + 1)]
    runs.clear()
    db["name"] = "madden_mu2026"                      # the live franchise keeps the parent's one pass
    wc.step_gm(2036, next_stage=True)
    assert runs == [(3, 1)]


def test_the_cli_offseason_stage_path_runs_the_whole_pass_budget(monkeypatch):
    """M-4666 N2: the CLI's `--stage`/`--next-stage` path runs a stage's whole pass budget through
    `run_stage_passes` (the M-4656 N-1 fix), so a tuning stage gets every pass and a live one still gets one.
    Previously the CLI path was untested, and an offseason `--stage` ran the pass loop for every stage."""
    calls = []

    class Cur:
        rowcount = 0

        def execute(self, *a, **k):
            pass

        def fetchone(self):
            return (1,)

        def fetchall(self):
            return []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return Cur()

        def commit(self):
            pass

        def rollback(self):
            pass

    monkeypatch.setattr("psycopg.connect", lambda *a, **k: Conn())
    monkeypatch.setattr("engines.gm_llm.make_llm", lambda *a, **k: None)
    monkeypatch.setattr("engines.gm_llm.flush", lambda *a, **k: None)
    monkeypatch.setattr(ge, "league_window", lambda cur: (2036, ge.OFFSEASON_WEEK, "OFFSEASON"))
    monkeypatch.setattr(ge, "read_stage", lambda cur, season: 2)
    monkeypatch.setattr(ge, "run_stage_passes",
                        lambda cur, season, stage, **kw: calls.append(stage)
                        or [{"proposals": [], "expired": [], "rechecked": [], "talks": {}}])
    ge.main(["--season", "2036", "--week", str(ge.OFFSEASON_WEEK), "--stage", "4", "--dry-run", "--no-llm"])
    assert calls == [4]                                    # an explicit stage runs the whole-pass loop once
    calls.clear()
    ge.main(["--season", "2036", "--next-stage", "--dry-run", "--no-llm"])
    assert calls == [3]                                    # next after the recorded stage 2


# ------------- M-4705 F2: the slack edges, either side, the tuning gate and the expiry text (ART-0011) ----
class _Cur2:
    def execute(self, q, a=None):
        return self


def _recheck(monkeypatch, da, db, tuning, window="OFFSEASON"):
    b = books(direction_a="REBUILD", direction_b="CONTEND")
    b["window"], b["tuning"] = window, tuning
    b["picks"][(2037, 1, 1)] = 1
    b["open"] = [{"id": 1, "status": "APPROVED", "origin": "ENGINE", "team_a_id": 1, "team_b_id": 2,
                  "trade_window": window, "assets": [pk(1, 1, 1, 2), pk(1, 2, 2, 1)]}]
    monkeypatch.setattr(ge, "check_legality", lambda *a, **k: {"cap": {"ok": True, "detail": "fits"}})
    monkeypatch.setattr(ge, "deltas", lambda d, v: (da, db, 0, 0))
    return ge.recheck_open(_Cur2(), b, valuer=ge.Valuer(b, FITS))


@pytest.mark.parametrize("side", [0, 1])
def test_the_recheck_slack_is_exactly_the_talks_slack_on_either_side(monkeypatch, side):
    """M-4705 F2 (ART-0011): the $2.5M slack is the same on either side, exactly the talks' slack at its edge and
    gone one dollar past it, and only on a tuning offseason. The old W7 test expired in season on "shape" and never
    tried a deal over $2.5M down, so a slack applied in season, doubled or given to one side survived."""
    import engines.gm_talks as gt
    s = gt.CPU_FLOOR_SLACK
    at = (lambda x: (x, 9_000_000)) if side == 0 else (lambda x: (9_000_000, x))
    assert _recheck(monkeypatch, *at(-s), True) == []                                     # theta is 0 at scale 0
    assert _recheck(monkeypatch, *at(-s - 1), True)[0][1].startswith("no longer accepted")
    assert _recheck(monkeypatch, *at(-1), False)[0][1].startswith("no longer accepted")   # live has no slack
    assert _recheck(monkeypatch, *at(-1), True, "IN_SEASON")[0][1].startswith("no longer accepted")


def test_the_expiry_text_names_only_the_side_under_the_bar(monkeypatch):
    """M-4705 F2 (ART-0011): an expiry names the side whose surplus is under the bar, not both."""
    out = _recheck(monkeypatch, -9_000_000, 100_000, True)
    assert "AAA surplus" in out[0][1] and "BBB" not in out[0][1]


def test_the_finders_decline_label_reads_the_tuning_flag(monkeypatch):
    """M-4705 F2: `find_packages` labels a refused package "buyer declines" or "seller declines" by comparing each
    side's surplus with that side's own threshold, tuning flag included. Dropping `b.get("tuning")` from that call
    left the label lying on every tuning database and no test failed."""
    b = star_books(direction_a="REBUILD", direction_b="CONTEND")
    b["window"] = "OFFSEASON"
    b = ge.finish_books(b)
    seen = []

    def thr(ctx, urgent=False, window="IN_SEASON", tuning=False):
        seen.append((window, tuning))
        return 0.0 if tuning else -2.0                       # the buyer's -1.0 clears 0.0, misses -2.0
    monkeypatch.setattr(ge, "threshold", thr)
    monkeypatch.setattr(ge, "accepts", lambda d, v, bb: (False, -1.0, 2.0))
    monkeypatch.setattr(ge, "check_legality", lambda *a, **k: {})
    monkeypatch.setattr(ge, "packages", lambda *a, **k: [{"assets": [pl(900, 2, 1)], "shape": None}])

    b["tuning"] = True
    buyer = ge.find_packages(b, ge.Valuer(b, FITS), 900)["teams"][0]
    assert buyer["best_miss"]["failed"] == ["buyer declines"]
    b["tuning"] = False
    seller = ge.find_packages(b, ge.Valuer(b, FITS), 900)["teams"][0]
    assert seller["best_miss"]["failed"] == ["seller declines"]
    assert (("OFFSEASON", True) in seen and ("OFFSEASON", False) in seen), "the tuning flag reaches threshold"


# ------------------------------------------------ stage cap reservation (M-4705 F4) ----
def _pending(b, deal, pid, status="APPROVED", window="OFFSEASON"):
    """An approved-but-unwritten proposal in the books, as read_books would load it from the store."""
    b["open"].append({"id": pid, "status": status, "trade_window": window, "team_a_id": deal["a"],
                      "team_b_id": deal["b"], "assets": list(deal["assets"])})
    return ge.finish_books(b)


def _two_receivers():
    """Two $6M veterans on team 2, each a legal one-for-a-4th buy for team 1."""
    return [make_player(901, 2, "WR", 80, hit=6_000_000, end=2038),
            make_player(902, 2, "CB", 79, hit=6_000_000, end=2038)]


def test_a_pending_approval_reserves_cap_against_the_next_deal_in_the_stage():
    """M-4705 F4 (ART-0009): two deals that each fit against the written books alone must not both be approved in
    one stage. Team 1 has $10M and a $3M margin, so a $6M deal leaves $4M and fits; a second $6M deal alone also
    leaves $4M, but together they leave -$2M. The first is approved and unwritten, the second must fail `cap`.
    On the parent (no reservation) the second passes: red for the right reason."""
    b = offseason_books(extra=_two_receivers(), cap_a=10_000_000)
    first = deal([pl(901, 2, 1), pk(4, 1, 1, 2)])
    second = deal([pl(902, 2, 1), pk(5, 1, 1, 2)])
    assert ge.check_legality(first, b)["cap"]["ok"]
    assert ge.check_legality(second, b)["cap"]["ok"]                    # each fits the books alone
    b = _pending(b, first, 7001)
    chk = ge.check_legality(second, b)["cap"]
    assert not chk["ok"], "the second $6M deal spent cap the first one already reserved"
    assert "AAA" in chk["detail"] and "after" in chk["detail"]


def test_an_expired_reservation_is_released_to_a_later_deal():
    """M-4725 case 2: when the re-check expires the approved deal its reservation goes back before the search."""
    b = offseason_books(extra=_two_receivers(), cap_a=10_000_000)
    first = deal([pl(901, 2, 1), pk(4, 1, 1, 2)])
    second = deal([pl(902, 2, 1), pk(5, 1, 1, 2)])
    b = _pending(b, first, 7002)
    assert not ge.check_legality(second, b)["cap"]["ok"]
    b["open"] = [p for p in b["open"] if p["id"] != 7002]               # recheck_open expired it
    b = ge.finish_books(b)
    assert ge.check_legality(second, b)["cap"]["ok"]


def test_a_recheck_excludes_the_deals_own_reservation():
    """M-4725 case 3: re-testing an approved deal must not count its own reservation, or a valid deal expires."""
    b = offseason_books(extra=_two_receivers(), cap_a=7_500_000)
    first = deal([pl(901, 2, 1), pk(4, 1, 1, 2)])                       # $6M: leaves $1.5M, fits
    b = _pending(b, first, 7003)
    small = deal([pl(902, 2, 1), pk(5, 1, 1, 2)])
    b["players"][902]["contract"]["years"] = {y: (1_000_000, False) for y in range(SEASON, 2039)}
    assert not ge.check_legality(small, b)["cap"]["ok"]                 # $7.5M - $6M - $1M < $1M margin
    assert ge.check_legality(small, b, ignore_proposals={7003})["cap"]["ok"]


def test_the_reservation_reserves_each_teams_net_decrease_only():
    """M-4725 case 4: both teams' net cap changes are reserved; the side that frees room is not credited, so pending
    room is not spendable before the write."""
    b = offseason_books(extra=_two_receivers(), cap_a=60_000_000, cap_b=60_000_000)
    b = ge.finish_books(b)
    assert b["reserved_cap"] == {}
    b = _pending(b, deal([pl(901, 2, 1), pk(4, 1, 1, 2)]), 7004)
    assert b["reserved_cap"][1] == 6_000_000                            # team 1 takes the $6M hit
    assert 2 not in b["reserved_cap"]                                   # team 2's freed room is not a credit


def test_reservations_are_off_live_and_off_in_season():
    """The gate is `is_tuning_cur` and the offseason/draft-day windows: a live database and an in-season batch keep
    the parent's arithmetic exactly (the live and in-season digests are pinned)."""
    deal_ = deal([pl(901, 2, 1), pk(4, 1, 1, 2)])
    tuned = offseason_books(extra=_two_receivers(), cap_a=10_000_000)
    tuned = _pending(tuned, deal_, 7005)
    assert tuned["reserved_cap"] == {1: 6_000_000}
    live = _pending(offseason_books(extra=_two_receivers(), cap_a=10_000_000), deal_, 7006)
    live["tuning"] = False
    live = ge.finish_books(live)
    assert live["reserved_cap"] == {} and live["_reserved_by_pid"] == {}
    in_season = _pending(offseason_books(extra=_two_receivers(), cap_a=10_000_000), deal_, 7007)
    in_season["window"] = "IN_SEASON"
    in_season = ge.finish_books(in_season)
    assert in_season["reserved_cap"] == {}


def test_a_draft_day_approval_reserves_against_the_stage_four_office():
    """M-4725 case 1: the walk approves DRAFT_DAY deals before the stage-4 office proposes; they are still unwritten,
    so stage 4 must see them in the ledger."""
    b = offseason_books(extra=_two_receivers(), cap_a=10_000_000)
    dd = deal([pl(901, 2, 1), pk(4, 1, 1, 2)])
    b = _pending(b, dd, 7008, window="DRAFT_DAY")                       # b["window"] stays OFFSEASON: stage 4
    assert b["reserved_cap"] == {1: 6_000_000}
    assert not ge.check_legality(deal([pl(902, 2, 1), pk(5, 1, 1, 2)]), b)["cap"]["ok"]


def test_the_construction_prefilter_sees_the_reservation():
    """The tuning construction prices cap in `_construction_gap`; a package that fits the written books must not be
    built once the stage's pending approvals have consumed the room."""
    b = offseason_books(extra=_two_receivers(), cap_a=9_000_000)
    core = [pl(901, 2, 1)]
    args = (b, ge.Valuer(b, FITS), 1, 2, core, [], [])
    assert ge._construction_gap(*args) is not None
    b = _pending(b, deal([pl(902, 2, 1), pk(4, 1, 1, 2)]), 7009)        # reserves $6M of the $9M
    assert ge._construction_gap(*args) is None


# ---------------- M-4735 T1/T2: ART-0015's missing tests and the re-check expiry release ----------------
class RCur:
    """INSERT ... RETURNING id gives 8001, 8002...; every other statement is accepted (ART-0015)."""
    def __init__(self):
        self.n = 8000
        self.rowcount = 1

    def execute(self, q, a=None):
        self.q = q
        return self

    def fetchone(self):
        self.n += 1
        return (self.n,)

    def fetchall(self):
        return []


def two(cap_a):
    """Two $6M buys for team 1 (ART-0015): `one` reserves on approval, `two_` is the deal that must not also fit."""
    b = offseason_books(extra=_two_receivers(), cap_a=cap_a)
    b["open"] = []
    return (ge.finish_books(b), deal([pl(901, 2, 1), pk(4, 1, 1, 2)]),
            deal([pl(902, 2, 1), pk(5, 1, 1, 2)]))


def test_recheck_expires_only_as_many_deals_as_the_cap_needs():
    """M-4735 T2 (ART-0015): $10M of room and two approved $6M deals. Each alone excludes only its own reservation,
    so both look illegal; the first expiry must release its reservation before the second is tested, leaving one
    kept. On c7f89d5e both expire."""
    b, one, two_ = two(10_000_000)
    b = _pending(_pending(b, one, 1), two_, 2)
    assert [i for i, _ in ge.recheck_open(RCur(), b)] == [1]


def test_a_dry_run_recheck_expires_only_as_many_deals_as_the_cap_needs():
    """M-4735 T2: a dry run releases the expired deal's reservation in memory too, so it reports the same expiry
    list as a write (and leaves the kept deal's own reservation in the ledger)."""
    b, one, two_ = two(10_000_000)
    b = _pending(_pending(b, one, 1), two_, 2)
    assert [i for i, _ in ge.recheck_open(RCur(), b, dry_run=True)] == [1]
    assert b["reserved_cap"] == {1: 6_000_000}                      # the kept deal still reserves its own $6M


def test_recheck_open_keeps_a_deal_only_its_own_reservation_would_fail():
    """M-4725 case 3 (ART-0015): a deal that fits once its own reservation is excluded must not expire. Counting
    the deal's own reservation against it expires a valid deal (the surviving mutant)."""
    b, one, _ = two(7_500_000)                                      # $6M leaves $1.5M, above the $1M margin
    assert ge.recheck_open(RCur(), _pending(b, one, 1)) == []


def test_store_approved_reserves_at_once():
    """M-4705 F4 (ART-0015): an APPROVED store appends the deal to `b["open"]` and refreshes the ledger inside the
    same call, so the next deal in the stage is priced against it (the `store` mutations 3 and 4)."""
    b, one, two_ = two(10_000_000)
    one = dict(one, da=0, db=0, la=0, lb=0, trigger="NEED", legality=ge.check_legality(one, b))
    assert ge.store(RCur(), b, one, ge.Valuer(b, FITS), {}, status="APPROVED")
    assert b["reserved_cap"] == {1: 6_000_000}
    assert not ge.check_legality(two_, b)["cap"]["ok"]


def test_proposed_deals_do_not_reserve():
    """M-4705 F4 (ART-0015): only an APPROVED deal reserves; a PROPOSED offer is not a commitment."""
    b, one, _ = two(10_000_000)
    assert _pending(b, one, 1, status="PROPOSED")["reserved_cap"] == {}


def test_a_cap_saving_deal_is_still_legal_over_a_spent_reservation():
    """M-4705 F4 (ART-0015): the reservation gate keeps the deal's own delta in it, so a salary dump that improves
    the cap is legal even when the team has already reserved more room than it has (the dump-exception mutant)."""
    b, one, _ = two(10_000_000)
    b = _pending(b, one, 1)
    b["reserved_cap"] = {2: 999_000_000}                            # team 2 sheds $6M in `two_`
    assert ge.check_legality(deal([pl(902, 2, 1)]), dict(b, reserved_cap={2: 999_000_000}))["cap"]["ok"]


def test_the_construction_prefilter_sees_the_counterparts_reservation():
    """M-4735 T1 (ART-0015): the tuning construction prices both sides; a package whose counterpart takes on salary
    must not be built once that team's pending approvals have consumed its room. Only the counterpart's half is
    reserved here, so ignoring exactly that reservation (the surviving prefilter mutant) builds it."""
    extra = [make_player(901, 2, "WR", 80, hit=6_000_000, end=2038),
             make_player(903, 1, "WR", 87, hit=12_000_000, end=2038),   # high salary, league value near 901's
             make_player(904, 1, "WR", 75, hit=6_000_000, end=2038)]
    b = offseason_books(extra=extra, cap_a=50_000_000, cap_b=10_000_000)
    core, ret = [pl(901, 2, 1)], [pl(903, 1, 2)]                    # initiator 1; counterpart 2 takes $6M net
    args = (b, ge.Valuer(b, FITS), 1, 2, core, ret, [])
    assert ge._construction_gap(*args) is not None                  # fits the written books
    b = _pending(b, deal([pl(904, 1, 2), pk(4, 1, 1, 2)]), 7010)    # reserves $6M of team 2's $10M
    assert b["reserved_cap"] == {2: 6_000_000}
    assert ge._construction_gap(*args) is None                      # the counterpart's half no longer fits


def _run_week_real_recheck(monkeypatch, b):
    """run_week with its database boundaries and search replaced but its own re-check and release block real."""
    import engines.gm_direction as gd
    import engines.gm_talks as gt
    monkeypatch.setattr(ge, "read_proposals", lambda *a, **k: [])
    monkeypatch.setattr(ge, "expire_stale", lambda *a, **k: [])
    monkeypatch.setattr(ge, "read_books", lambda *a, **k: b)
    monkeypatch.setattr(ge, "injury_triggers", lambda books: {})
    monkeypatch.setattr(ge, "initiator_order", lambda books, rng: ([], []))
    monkeypatch.setattr(ge, "is_tuning_cur", lambda cur: True)
    monkeypatch.setattr(ge, "run_budget", lambda *a, **k: (
        {"target": 0, "executed": 0, "e_w": 0.0, "p_exec": 0.0, "n": 0}, 9))
    monkeypatch.setattr(ge.tv, "fits_from_db", lambda cur, season: FITS)
    monkeypatch.setattr(gd, "read_league", lambda *a, **k: {})
    monkeypatch.setattr(gd, "compute", lambda rows, week: {})
    monkeypatch.setattr(gd, "write", lambda *a, **k: None)
    empty = {"talks": [], "agreed": [], "stalled": [], "teams": set()}
    monkeypatch.setattr(gt, "resume_talks", lambda *a, **k: empty)
    monkeypatch.setattr(gt, "run_talks", lambda *a, **k: dict(empty))
    return ge.run_week(object(), SEASON, ge.OFFSEASON_WEEK, dry_run=True, log=lambda m: None)


def test_run_week_drops_an_expired_deal_before_the_search_and_releases_its_reservation(monkeypatch):
    """M-4735 T1 (ART-0015 items 6 and 7), driven through `run_week` itself: the re-check expires a deal whose own
    cap row has shrunk, and the run must drop it from `b["open"]`, clear its booking AND refresh the ledger before
    the search. Removing the drop block leaves the deal booked and reserved; removing the refresh alone leaves the
    stale reservation (both mutants survive otherwise)."""
    b = offseason_books(extra=_two_receivers(), cap_a=10_000_000)
    first = deal([pl(901, 2, 1), pk(4, 1, 1, 2)])
    b = _pending(b, first, 7101)
    b["cap"][1]["cap_space"] = 2_000_000                            # the deal no longer fits the written books
    b = ge.finish_books(b)
    assert b["reserved_cap"] == {1: 6_000_000}
    rep = _run_week_real_recheck(monkeypatch, b)
    assert [pid for pid, _ in rep["rechecked"]] == [7101]
    assert all(p["id"] != 7101 for p in b["open"])                  # dropped before the search
    assert 901 not in b["booked_players"] and (2037, 4, 1) not in b["booked_picks"]
    assert b["reserved_cap"] == {} and b["_reserved_by_pid"] == {}  # the ledger is refreshed
