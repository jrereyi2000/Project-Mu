"""Transactions engine (docs/done/V2_CORE_BUILD_PLAN.md §2.4, U11). Synthetic 32-team leagues and a fake
cursor only: no database."""
import pytest

from engines import contracts_engine as ce
from engines import transactions_engine as te
from engines import trade_value as tv
from engines.free_agency_engine import run_wave

S = 2036                                   # league_state season (its offseason)
T = S + 1                                  # league year of offseason moves
FITS = tv.build_fits([], [], [])
CAP = ce.CBA["REFERENCE_CAP"]
TEAMS = list(range(1, 33))
# group -> (position, starters)
GROUPS = {"QB": ("QB", 1), "RB": ("HB", 1), "WR": ("WR", 3), "TE": ("TE", 1), "OT": ("LT", 2), "IOL": ("C", 3),
          "EDGE": ("LEDG", 2), "DT": ("DT", 2), "LB": ("MIKE", 2), "CB": ("CB", 3), "S": ("FS", 2), "K": ("K", 1),
          "P": ("P", 1)}


def contract(aav, length=3, ctype="STANDARD", bonus=0, signed=None, drafted_round=None):
    c = te.make_contract(aav, length, ctype, signed, bonus_share=0.0, guar_share=0.0, drafted_round=drafted_round)
    if bonus:
        per = bonus // length
        c["bonus_by_year"] = [per] * length
        c["salary_by_year"] = [s - per for s in c["salary_by_year"]]
    return c


def player(pid, team, group, ovr, age=26, yoe=4, aav=2_000_000, length=3, start=S, status="ROSTER", dev="Normal",
           **ckw):
    pos = GROUPS[group][0]
    p = {"id": pid, "team_id": team, "pos": pos, "group": group, "ovr": ovr, "age": age, "dev": dev, "yoe": yoe,
         "rookie_season": S - yoe, "status": status, "contract": None, "contract_start": None}
    if status == "ROSTER":
        p["contract"] = contract(aav, length, signed=ckw.pop("signed", start), **ckw)
        p["contract_start"] = start
    return p


class Ids:
    def __init__(self, start=1):
        self.n = start

    def __call__(self):
        self.n += 1
        return self.n


def base_league(extra=None, wins=None, roster_size=37):
    """32 teams, each with every starter slot at 75 OVR plus one 65 backup per group (37 players), contracts
    running through S + 2 (no expiring deals), then 60-OVR WR fillers up to roster_size."""
    ids = Ids(100_000)
    players = {}
    for t in TEAMS:
        for g, (_, n) in GROUPS.items():
            for _ in range(n):
                p = player(ids(), t, g, 75)
                players[p["id"]] = p
            p = player(ids(), t, g, 65, aav=1_000_000)
            players[p["id"]] = p
        for _ in range(roster_size - 37):
            p = player(ids(), t, "WR", 60, aav=900_000)
            players[p["id"]] = p
    for p in extra or []:
        players[p["id"]] = p
    wins = wins or {}
    teams = {t: {"team_id": t, "abbr": f"T{t}", "wins": wins.get(t, 8), "losses": 17 - wins.get(t, 8),
                 "direction": None, "popularity_index": 50} for t in TEAMS}
    return {"season": S, "target": T, "teams": teams, "cap": {t: CAP for t in TEAMS}, "players": players,
            "fits": FITS}


def by_kind(moves, kind):
    return [m for m in moves if m["kind"] == kind]


# ------------------------------------------------------------- re-signing ----
def test_resign_keeps_valuable_cheap_player_and_lets_overpaid_go():
    star = player(1, 1, "WR", 79, age=25, yoe=5, aav=1_000_000, length=3, start=S - 2, dev="Superstar")
    old = player(2, 1, "WR", 66, age=33, yoe=11, aav=9_000_000, length=3, start=S - 2)
    lg = base_league([star, old])
    moves = te.plan_resign(lg, "seed")
    mine = {m["player_id"]: m for m in moves if m["team_id"] == 1}
    assert mine[1]["kind"] == "CONTRACT" and mine[1]["offer_kind"] == "RESIGN"
    c = mine[1]["contract"]
    assert c["signed_season"] == T and c["length"] == mine[1]["years"] and mine[1]["value"] > 0
    assert mine[2]["kind"] == "LET_GO" and mine[2]["value"] <= 0
    # no other team has an expiring deal, so no other moves at all
    assert {m["team_id"] for m in moves} == {1}


def test_resign_tenders_young_players_and_tags_at_most_one():
    erfa = player(3, 2, "WR", 70, age=23, yoe=1, aav=900_000, length=2, start=S - 1)
    rfa = player(4, 2, "CB", 76, age=24, yoe=2, aav=900_000, length=3, start=S - 2)
    lg = base_league([erfa, rfa])
    mine = {m["player_id"]: m for m in te.plan_resign(lg, "s")}
    assert mine[3]["kind"] == "CONTRACT" and mine[3]["tender"] == "ERFA"
    assert mine[3]["contract"]["salary_by_year"] == [ce.tender_value("ERFA", 2, CAP)]
    assert mine[4]["kind"] == "CONTRACT" and mine[4]["tender"] == "RFA_SECOND"
    # several 80+ stars: whatever the seed says about testing the market, one tag per team at most
    stars = [player(10 + i, 3, "EDGE", 88, age=26, yoe=6, aav=1_000_000, start=S - 2) for i in range(6)]
    for seed in ("a", "b", "c", "d"):
        moves = te.plan_resign(base_league(stars), seed)
        assert len(by_kind(moves, "TAG")) <= 1
        for m in by_kind(moves, "TAG"):
            assert m["contract"]["contract_type"] == "FRANCHISE_NONEXCL" and m["contract"]["length"] == 1


def test_resign_respects_cap_room():
    star = player(1, 1, "WR", 79, age=25, yoe=5, aav=1_000_000, start=S - 2, dev="Superstar")
    lg = base_league([star])
    lg["cap"][1] = te.payroll(lg, 1) + 1_000_000          # 1M of room before the buffer: nothing fits
    m = [m for m in te.plan_resign(lg, "s") if m["player_id"] == 1][0]
    assert m["kind"] == "LET_GO" and "cap room" in m["reason"]


def test_extension_only_when_eligible():
    # a starter entering his final year (ends T); valuable: a 78 Superstar on a cheap deal
    signed_last_year = player(5, 4, "CB", 82, age=25, yoe=4, aav=1_000_000, length=2, start=S, signed=S - 1,
                              dev="Superstar")
    signed_this_year = player(6, 5, "CB", 82, age=25, yoe=4, aav=1_000_000, length=2, start=S, signed=S,
                              dev="Superstar")
    signed_this_year["contract"]["signed_week"] = 10
    lg = base_league([signed_last_year, signed_this_year])
    ok, _ = ce.extension_eligible(dict(signed_this_year["contract"], current_year=0), signed_this_year, S,
                                  te.RESIGN_WEEK)
    assert not ok
    moves = {m["player_id"]: m for m in te.plan_resign(lg, "s")}
    assert moves[5]["kind"] == "EXTENSION"
    ext = moves[5]["contract"]
    assert ext["length"] == 1 + moves[5]["years"] and ext["salary_by_year"][0] == 1_000_000
    assert 6 not in moves                                   # ineligible: he plays out the deal


def test_fifth_year_option_for_first_round_rookie():
    # a 1st-round rookie deal entering year 4 (drafted S - 2), a backup: no extension, but the option year pays
    rookie = player(7, 6, "QB", 74, age=24, yoe=2, aav=900_000, length=4, start=S - 2, ctype="ROOKIE",
                    drafted_round=1)
    lg = base_league([rookie])
    moves = {m["player_id"]: m for m in te.plan_resign(lg, "s")}
    assert moves[7]["kind"] == "OPTION" and moves[7]["tier"] == 4
    assert moves[7]["contract"]["contract_type"] == "FIFTH_YEAR_OPTION"
    assert moves[7]["contract"]["length"] == 2
    assert moves[7]["contract"]["salary_by_year"] == [900_000, moves[7]["salary"]]


# ------------------------------------------------------------ free agency ----
def fa(pid, group, ovr, age=27, yoe=5):
    return player(pid, None, group, ovr, age=age, yoe=yoe, status="FA")


def test_offers_respect_cap_room_and_roster_limit_and_carry_team_market():
    pool = [fa(900 + i, g, 82) for i, g in enumerate(["QB", "WR", "CB", "EDGE", "OT", "S"] * 3)]
    lg = base_league(pool)
    # team 1: full offseason roster; team 2: two spots; team 3: almost no cap room
    fillers = Ids(500_000)
    for t, n in ((1, te.OFFSEASON_ROSTER_LIMIT - 37), (2, te.OFFSEASON_ROSTER_LIMIT - 2 - 37)):
        for _ in range(n):
            p = player(fillers(), t, "WR", 60, aav=900_000)
            lg["players"][p["id"]] = p
    lg["cap"][3] = te.payroll(lg, 3) + int(CAP * te.CAP_BUFFER_SHARE) + 500_000
    offers = te.plan_offers(lg, "FREE_AGENCY", 3, "seed")
    teams = {o["team_id"] for o in offers}
    assert 1 not in teams and 3 not in teams
    assert len([o for o in offers if o["team_id"] == 2]) <= 2
    assert len(teams) >= 20                                 # the rest of the league bids
    ctxs = te.contexts(lg)
    for t in teams:
        mine = [o for o in offers if o["team_id"] == t]
        assert len(mine) <= min(te.OFFERS_PER_WAVE, te.roster_limit("FREE_AGENCY") - ctxs[t]["roster_count"])
        assert sum(ce.cap_hit(o["contract"], 0) for o in mine) <= ctxs[t]["cap_room"]
    for o in offers:
        assert o["team"]["team_id"] == o["team_id"] and o["market"] is FITS["market"]
        assert o["kind"] == "FREE_AGENT" and o["wave"] == 3 and o["stage"] == "FREE_AGENCY"
        assert o["total_value"] == sum(o["contract"]["salary_by_year"]) + sum(o["contract"]["bonus_by_year"])
    decisions = run_wave(pool, offers, 3, "seed")
    assert decisions and {d["status"] for d in decisions} <= {"ACCEPT", "REJECT", "COUNTER"}
    signs = te.signings_from_decisions(decisions, offers)
    assert all(s["kind"] == "SIGN" and s["contract"] for s in signs)
    assert len({s["player_id"] for s in signs}) == len(signs)


def test_offers_wave_tiers():
    pool = [fa(901, "QB", 90), fa(902, "QB", 78)]
    offers = te.plan_offers(base_league(pool), "FREE_AGENCY", 1, "s")
    assert offers and {o["player_id"] for o in offers} == {901}


def test_market_needs_shape():
    needs = te.market_needs(base_league())
    assert set(needs) == set(TEAMS)
    assert all(n["roster_spots"] == te.ROSTER_LIMIT - 37 for n in needs.values())


# --------------------------------------------------------------- cut-down ----
def test_cutdown_reaches_limit_for_all_teams():
    lg = base_league(roster_size=70)
    moves = te.plan_cutdown(lg)
    assert all(m["kind"] == "RELEASE" for m in moves)
    per = {}
    for m in moves:
        per[m["team_id"]] = per.get(m["team_id"], 0) + 1
    assert per == {t: 70 - te.ROSTER_LIMIT for t in TEAMS}
    starters = {pid for c in te.contexts(lg).values() for pid in c["starter_ids"]}
    assert not starters & {m["player_id"] for m in moves}
    assert te.ROSTER_LIMIT == 65


def test_cutdown_prefers_higher_cut_savings_at_equal_value():
    lg = base_league(roster_size=te.ROSTER_LIMIT)
    # two identical 50-OVR backups on team 9: one with prorated bonus (dead money), one without
    a = player(1, 9, "WR", 50, aav=1_500_000, bonus=1_200_000)
    b = player(2, 9, "WR", 50, aav=1_500_000)
    lg["players"].update({1: a, 2: b})
    moves = [m for m in te.plan_cutdown(lg) if m["team_id"] == 9]
    assert len(moves) == 2
    assert {m["player_id"] for m in moves} == {1, 2}
    assert moves[0]["player_id"] == 2 and moves[0]["cut_savings"] > moves[1]["cut_savings"]
    lg["players"].pop(1)
    moves = [m for m in te.plan_cutdown(lg) if m["team_id"] == 9]
    assert [m["player_id"] for m in moves] == [2]


# -------------------------------------------- offseason roster limit (M-3307) ----
def test_the_offseason_limit_is_80_and_the_season_limit_is_65():
    """M-3307: `Mu Base` installs M27-Pre80Cut65SalaryCapADD40Pr3yVer1-1 (pre-80, cut-65), so a team carries 80
    through the offseason stages before the cut-down and 65 from the cut-down on. ROSTER_LIMIT stays the in-season
    number."""
    assert te.ROSTER_LIMIT == 65 and te.OFFSEASON_ROSTER_LIMIT == 80
    for stage in ("OFFSEASON_START", "RESIGN", "FREE_AGENCY", "COMBINE", "PRO_DAY", "DRAFT", "UDFA", "PRESEASON"):
        assert te.roster_limit(stage) == te.OFFSEASON_ROSTER_LIMIT
        assert te.target_season(2027, stage=stage) == 2028
    for stage in (None, "CUTDOWN"):
        assert te.roster_limit(stage) == te.ROSTER_LIMIT       # a caller with no stage keeps 65


def test_a_team_at_72_gets_eight_spots_and_bids_in_the_offseason_and_none_in_season():
    """M-3307's headline case: 72 bodies are seven over the season's 65 but eight under the offseason's 80. Today
    `spots = 65 - 72 = -7` and every team's wave is empty."""
    pool = [fa(900 + i, g, 82) for i, g in enumerate(["QB", "WR", "CB", "EDGE", "OT", "S"] * 3)]
    lg = base_league(pool, roster_size=72)
    assert {c["roster_count"] for c in te.contexts(lg).values()} == {72}
    offers = te.plan_offers(lg, "FREE_AGENCY", 3, "seed")
    assert offers and {o["stage"] for o in offers} == {"FREE_AGENCY"}
    per = {}
    for o in offers:
        per[o["team_id"]] = per.get(o["team_id"], 0) + 1
    assert len(per) >= 20
    assert all(1 <= n <= min(te.OFFERS_PER_WAVE, 8) for n in per.values())
    assert te.roster_limit("FREE_AGENCY") - 72 == 8             # the mod's 80, not 65
    assert te.plan_offers(lg, None, None, "seed") == []        # in season: 65 - 72 = -7, no offer at all


def test_cutdown_still_brings_a_72_man_offseason_roster_to_65():
    """The cut-down is what takes the offseason's 80 down to 65: it cuts to ROSTER_LIMIT in every stage, and a
    roster over 65 is exactly what it is for, never a reason to refuse (M-3307)."""
    lg = base_league(roster_size=72)
    moves = te.plan_cutdown(lg)
    assert all(m["kind"] == "RELEASE" for m in moves)
    per = {}
    for m in moves:
        per[m["team_id"]] = per.get(m["team_id"], 0) + 1
    assert per == {t: 72 - te.ROSTER_LIMIT for t in TEAMS}     # 7 each, to 65 not 80
    assert all(len(ros["roster"]) - per[t] == 65 for t, ros in te.rosters(lg).items())


def test_the_in_season_65_still_binds_waivers_and_the_practice_squad():
    """M-3307's regression: 80 is the offseason's number only. Waivers still treats a team at 70 as over the limit
    (a paired release), and the practice squad still demotes an 80-man roster down to ROSTER_LIMIT=65 (cutdown /
    offseason) and MAX_ACTIVE=63 (in season), preserving the waiver-demotion routing on main."""
    lg = base_league([player(1, 1, "QB", 90, aav=1_000_000)], roster_size=te.ROSTER_LIMIT + 5)
    moves, claims = te.plan_waivers(lg, [1], "s")
    claim = by_kind(moves, "WAIVER_CLAIM")[0]
    assert claim["team_id"] != 1
    rel = by_kind(moves, "RELEASE")
    assert [r["team_id"] for r in rel] == [claim["team_id"]] and rel[0]["for_player_id"] == 1
    lg2 = base_league(roster_size=te.OFFSEASON_ROSTER_LIMIT)
    for p in lg2["players"].values():
        if p["ovr"] == 60:                                      # the fillers are practice-squad eligible
            p["yoe"] = 0
    # Offseason RESIGN (week=25): direct PS_DEMOTE up to PRACTICE_SQUAD_LIMIT=12
    demotes = [m for m in te.plan_practice_squad(lg2, "s", week=25) if m["team_id"] == 7 and m["kind"] == "PS_DEMOTE"]
    assert len(demotes) == te.PRACTICE_SQUAD_LIMIT              # 80 down to 68: it demotes, 80 is not the limit
    # Cutdown (week=None): non-vested excess goes via waiver RELEASE down to ROSTER_LIMIT=65
    cut_rels = [m for m in te.plan_practice_squad(lg2, "s") if m["team_id"] == 7 and m.get("waiver_demotion")]
    assert len(cut_rels) == te.OFFSEASON_ROSTER_LIMIT - te.ROSTER_LIMIT
    # In season (target=S, week=1): non-vested excess goes via waiver RELEASE down to MAX_ACTIVE=63
    lg3 = base_league(roster_size=te.OFFSEASON_ROSTER_LIMIT)
    lg3["target"] = S
    for p in lg3["players"].values():
        if p["ovr"] == 60:
            p["yoe"] = 0
    in_rels = [m for m in te.plan_practice_squad(lg3, "s", week=1) if m["team_id"] == 7 and m.get("waiver_demotion")]
    assert len(in_rels) == te.OFFSEASON_ROSTER_LIMIT - te.MAX_ACTIVE


# ---------------------------------------------------------------- waivers ----
def test_waivers_worst_record_first_one_award_per_player():
    wins = {t: 4 + (t % 10) for t in TEAMS}
    star = player(1, 1, "QB", 90, aav=1_000_000)
    star2 = player(2, 2, "CB", 88, aav=1_000_000)
    junk = player(3, 3, "WR", 40, aav=5_000_000)
    lg = base_league([star, star2, junk], wins=wins)
    moves, claims = te.plan_waivers(lg, [1, 2, 3], "seed")
    order = te.waiver_order(lg, "seed")
    assert [te.win_pct(lg["teams"][t]) for t in order] == sorted(te.win_pct(lg["teams"][t]) for t in order)
    for pid in (1, 2):
        mine = [c for c in claims if c["player_id"] == pid]
        assert sum(c["awarded"] for c in mine) == 1
        won = next(c for c in mine if c["awarded"])
        assert won["priority"] == min(c["priority"] for c in mine)
        assert lg["players"][pid]["team_id"] not in {c["team_id"] for c in mine}
        assert won["team_id"] == next(t for t in order if t != lg["players"][pid]["team_id"])
    assert not [c for c in claims if c["player_id"] == 3]   # unclaimed: stays a free agent
    claims_moves = by_kind(moves, "WAIVER_CLAIM")
    assert sorted(m["player_id"] for m in claims_moves) == [1, 2]
    assert all(m["contract"]["length"] == 2 for m in claims_moves)   # S..S+2 deal, from T: 2 years left


def test_waivers_at_the_limit_claim_with_a_paired_release():
    lg = base_league([player(1, 1, "QB", 90, aav=1_000_000)], roster_size=te.ROSTER_LIMIT)
    moves, claims = te.plan_waivers(lg, [1], "s")
    claim = by_kind(moves, "WAIVER_CLAIM")[0]
    rel = by_kind(moves, "RELEASE")
    assert len(rel) == 1 and rel[0]["team_id"] == claim["team_id"] and rel[0]["for_player_id"] == 1


# ---------------------------------------------------------- practice squad ----
def test_practice_squad_limit_and_eligibility():
    pool = [fa(2000 + i, "WR", 55 + i % 10, age=23, yoe=i % 3) for i in range(120)]
    pool += [fa(3000 + i, "CB", 66, age=30, yoe=8) for i in range(80)]           # veterans: 4 per team at most
    lg = base_league(pool)
    # team 4's squad: 13 players, 6 of them veterans
    ids = Ids(600_000)
    for i in range(13):
        p = player(ids(), 4, "LB", 50 + i, age=28 if i < 6 else 22, yoe=6 if i < 6 else 1, status="PS")
        lg["players"][p["id"]] = p
    moves = te.plan_practice_squad(lg, "seed")
    ps = {t: [p for p in lg["players"].values() if p["status"] == "PS" and p["team_id"] == t] for t in TEAMS}
    for m in moves:
        p = lg["players"][m["player_id"]]
        if m["kind"] == "SIGN":
            assert m["list"] == "PracticeSquad" and m["contract"] is None
            ps[m["team_id"]].append(p)
        elif m["kind"] == "RELEASE":
            assert m["list"] == "PracticeSquad"
            ps[m["team_id"]].remove(p)
        elif m["kind"] == "PS_PROMOTE":
            ps[m["team_id"]].remove(p)
            assert m["contract"]["contract_type"] == "MINIMUM"
    signed = {m["player_id"] for m in by_kind(moves, "SIGN")}
    assert len(signed) == len(by_kind(moves, "SIGN"))      # nobody signs twice
    for t, squad in ps.items():
        assert len(squad) <= te.PRACTICE_SQUAD_LIMIT
        assert sum(1 for p in squad if te.ps_eligible(p, lg) == "VETERAN") <= te.PS_VETERAN_SLOTS
    assert len([m for m in moves if m["kind"] == "RELEASE" and m["team_id"] == 4]) >= 1
    assert len({m["team_id"] for m in by_kind(moves, "SIGN")}) >= 15


def test_practice_squad_demotes_over_the_limit_and_promotes_into_open_spots():
    lg = base_league(roster_size=te.ROSTER_LIMIT + 2)
    for p in lg["players"].values():                        # team 7's fillers are 2nd-year players (non-vested -> waivers)
        if p["team_id"] == 7 and p["ovr"] == 60:
            p["yoe"] = 0
    moves_t7 = [m for m in te.plan_practice_squad(lg, "s") if m["team_id"] == 7]
    assert len(by_kind(moves_t7, "RELEASE")) == 2
    assert all(m.get("waiver_demotion") is True and m.get("list") == "Roster" for m in by_kind(moves_t7, "RELEASE"))
    assert by_kind(moves_t7, "PS_DEMOTE") == []
    # Vested veterans (yoe=4 -> acc=5 >= 4) at cutdown are exempt from waivers -> direct PS_DEMOTE
    moves_t8 = [m for m in te.plan_practice_squad(lg, "s") if m["team_id"] == 8]
    assert len(by_kind(moves_t8, "PS_DEMOTE")) == 2
    lg2 = base_league()
    ps = player(42, 8, "WR", 77, age=22, yoe=1, status="PS")      # better than team 8's weakest WR starter
    lg2["players"][42] = ps
    promo = [m for m in te.plan_practice_squad(lg2, "s") if m["kind"] == "PS_PROMOTE"]
    assert [m["player_id"] for m in promo] == [42]
    assert promo[0]["contract"]["salary_by_year"] == [ce.minimum_salary(2, CAP)]


def test_plan_practice_squad_in_season_uses_max_active_excluding_ir():
    # target == season -> in-season MAX_ACTIVE = 63 (excluding IR), never ROSTER_LIMIT = 65
    lg = base_league(roster_size=te.MAX_ACTIVE + 2)
    lg["target"] = S
    # Team 7: 61 active + 4 IR (= 65 total) + worthy PS player -> promotes 1, demotes 0
    t7_roster = [p for p in lg["players"].values() if p["team_id"] == 7 and p["status"] == "ROSTER"]
    for p in t7_roster[:4]:
        p["ir"] = True
    ps7 = player(777, 7, "WR", 78, age=22, yoe=1, status="PS")
    lg["players"][777] = ps7
    # Team 8: 64 active + 1 IR (= 65 total) -> demotes 1 healthy non-IR non-starter, never the IR player
    t8_roster = sorted((p for p in lg["players"].values() if p["team_id"] == 8 and p["status"] == "ROSTER"),
                       key=lambda x: x["id"])
    t8_roster[0]["ir"] = True
    for p in t8_roster[1:]:
        if p["ovr"] == 60:
            p["yoe"] = 0
    # Team 9: 64 active + 0 IR + 12 PS -> PS at PRACTICE_SQUAD_LIMIT (12), waived demotion still cuts to MAX_ACTIVE
    for i in range(te.PRACTICE_SQUAD_LIMIT):
        lg["players"][90_000 + i] = player(90_000 + i, 9, "WR", 58, age=22, yoe=0, status="PS")
    t9_roster = [p for p in lg["players"].values() if p["team_id"] == 9 and p["status"] == "ROSTER"]
    t9_roster[-1]["id"]  # ensure 65 -> drop 1 so 64 active
    del lg["players"][t9_roster[-1]["id"]]

    moves = te.plan_practice_squad(lg, "s")
    t7_moves = [m for m in moves if m["team_id"] == 7]
    assert by_kind(t7_moves, "PS_DEMOTE") == []
    assert [m["player_id"] for m in by_kind(t7_moves, "PS_PROMOTE")] == [777]
    assert by_kind(t7_moves, "PS_PROMOTE")[0]["contract"]["salary_by_year"] == [ce.minimum_salary(1, CAP)]

    t8_releases = [m for m in moves if m["team_id"] == 8 and m["kind"] == "RELEASE"]
    assert len(t8_releases) == 1 and t8_releases[0].get("waiver_demotion") is True
    assert t8_releases[0]["player_id"] != t8_roster[0]["id"]
    assert [m for m in moves if m["team_id"] == 8 and m["kind"] == "PS_DEMOTE"] == []

    t9_demotes = [m for m in moves if m["team_id"] == 9 and m["kind"] == "PS_DEMOTE"]
    assert t9_demotes == []
    t9_releases = [m for m in moves if m["team_id"] == 9 and m["kind"] == "RELEASE" and m.get("list") == "Roster"]
    assert len(t9_releases) == 1 and t9_releases[0].get("waiver_demotion") is True


def test_practice_squad_passes_week_and_respects_in_season_ir(fake_fits):
    lg = base_league(roster_size=te.MAX_ACTIVE + 1)
    t1_non_starters = [p for p in lg["players"].values()
                       if p["team_id"] == 1 and p["status"] == "ROSTER" and p["ovr"] == 60]
    ir_pid = t1_non_starters[0]["id"]
    # Without week=17 (offseason target = S+1), roster_size 64 <= ROSTER_LIMIT 65 -> 0 demotes.
    # With week=17 (in-season target = S), team 1 has 63 active + 1 IR -> 0 demotes; team 2 has 64 active -> 1 waiver RELEASE.
    for p in lg["players"].values():
        if p["ovr"] == 60:
            p["yoe"] = 0

    class IrCursor(FakeCursor):
        def __init__(self, src):
            super().__init__(src)
            self.ir_weeks = []

        def execute(self, sql, params=None):
            s = " ".join(sql.split())
            if s.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
                self._rows = []
            elif "to_regclass('injuries')" in s:
                self._rows = [(True,)]
            elif "FROM injuries" in s:
                self.ir_weeks.append(params)
                self._rows = [(ir_pid,)]
            else:
                super().execute(sql, params)

    cur = IrCursor(lg)
    moves = te.practice_squad(cur, S, "seed", week=17)
    assert cur.ir_weeks == [(S, 17)]
    assert [m for m in moves if m["team_id"] == 1 and m["kind"] in ("PS_DEMOTE", "RELEASE")] == []
    t2_rel = [m for m in moves if m["team_id"] == 2 and m["kind"] == "RELEASE"]
    assert len(t2_rel) == 1 and t2_rel[0].get("waiver_demotion") is True


def test_prorated_minimum_salary_scales_regular_season_weeks_and_floors_postseason():
    full = ce.minimum_salary(2, CAP)
    assert te.prorated_minimum_salary(2, CAP, week=None) == full
    assert te.prorated_minimum_salary(2, CAP, week=1) == full
    assert te.prorated_minimum_salary(2, CAP, week=10) == int(round(full * 9 / 18))
    assert te.prorated_minimum_salary(2, CAP, week=17) == int(round(full * 2 / 18))
    assert te.prorated_minimum_salary(2, CAP, week=18) == int(round(full / 18))
    assert te.prorated_minimum_salary(2, CAP, week=19) == int(round(full / 18))
    assert te.prorated_minimum_salary(2, CAP, week=24) == full


def test_plan_practice_squad_in_season_prorates_promotion_and_waives_post_deadline():
    lg = base_league(roster_size=te.MAX_ACTIVE + 1)
    lg["target"] = S
    lg["week"] = 17
    # Team 7: 62 active + worthy PS player -> promotes with week-17 prorated minimum
    t7_roster = [p for p in lg["players"].values() if p["team_id"] == 7 and p["status"] == "ROSTER"]
    del lg["players"][t7_roster[-1]["id"]]
    del lg["players"][t7_roster[-2]["id"]]
    lg["players"][777] = player(777, 7, "WR", 78, age=23, yoe=2, status="PS")

    # Team 8: 64 active, lowest non-starter is a vested veteran (yoe=4) + 4 PS vets -> still waived (no PS vet slot gate)
    t8_fillers = sorted((p for p in lg["players"].values()
                         if p["team_id"] == 8 and p["status"] == "ROSTER" and p["ovr"] == 60),
                        key=lambda x: x["id"])
    for p in t8_fillers:
        p["yoe"] = 4
    vet_pid = t8_fillers[0]["id"]
    for i in range(te.PS_VETERAN_SLOTS):
        lg["players"][88_000 + i] = player(88_000 + i, 8, "WR", 58, age=29, yoe=6, status="PS")

    # Team 9: 64 active, lowest non-starter has yoe=3 (RFA, < 4) -> also goes through waivers (RELEASE)
    t9_fillers = sorted((p for p in lg["players"].values()
                         if p["team_id"] == 9 and p["status"] == "ROSTER" and p["ovr"] == 60),
                        key=lambda x: x["id"])
    for p in t9_fillers:
        p["yoe"] = 3
    rfa_pid = t9_fillers[0]["id"]

    moves = te.plan_practice_squad(lg, "s")
    t7_promos = [m for m in moves if m["team_id"] == 7 and m["kind"] == "PS_PROMOTE"]
    assert [m["player_id"] for m in t7_promos] == [777]
    assert t7_promos[0]["contract"]["salary_by_year"] == [te.prorated_minimum_salary(2, CAP, week=17)]

    t8_moves = [m for m in moves if m["team_id"] == 8]
    assert [m for m in t8_moves if m["kind"] == "PS_DEMOTE"] == []
    assert [m["player_id"] for m in t8_moves if m["kind"] == "RELEASE"] == [vet_pid]
    assert [m for m in moves if m["player_id"] == vet_pid and m["kind"] == "SIGN"] == []

    t9_moves = [m for m in moves if m["team_id"] == 9]
    assert [m for m in t9_moves if m["kind"] == "PS_DEMOTE"] == []
    assert [m["player_id"] for m in t9_moves if m["kind"] == "RELEASE"] == [rfa_pid]


def test_plan_practice_squad_pre_deadline_exempts_vested_veterans_and_waives_non_vested():
    lg = base_league(roster_size=te.MAX_ACTIVE + 1)
    lg["target"] = S
    lg["week"] = 5  # <= TRADE_DEADLINE_WEEK (8)
    t8_fillers = sorted((p for p in lg["players"].values()
                         if p["team_id"] == 8 and p["status"] == "ROSTER" and p["ovr"] == 60),
                        key=lambda x: x["id"])
    for p in t8_fillers:
        p["yoe"] = 4
    vet_pid = t8_fillers[0]["id"]

    t9_fillers = sorted((p for p in lg["players"].values()
                         if p["team_id"] == 9 and p["status"] == "ROSTER" and p["ovr"] == 60),
                        key=lambda x: x["id"])
    for p in t9_fillers:
        p["yoe"] = 3
    rfa_pid = t9_fillers[0]["id"]

    moves = te.plan_practice_squad(lg, "s")
    assert [m["player_id"] for m in moves if m["team_id"] == 8 and m["kind"] == "PS_DEMOTE"] == [vet_pid]
    assert [m["player_id"] for m in moves if m["team_id"] == 9 and m["kind"] == "RELEASE"] == [rfa_pid]


def test_ls_position_group_and_top_active_ls_protection():
    from engines.gm_direction import SLOTS, TRADE_POS_WEIGHT, position_group

    assert position_group("LS") == "LS"
    assert position_group("ls") == "LS"
    assert SLOTS["LS"] == 1
    assert "LS" in TRADE_POS_WEIGHT

    lg = base_league(roster_size=te.MAX_ACTIVE)
    lg["target"] = S
    lg["week"] = 17
    # Team 1: 1 low-OVR active LS (55 OVR) -> 64 active, must NEVER demote/waive its sole LS
    sole_ls = {"id": 9101, "team_id": 1, "pos": "LS", "group": "LS", "ovr": 55, "age": 27, "dev": "Normal",
               "yoe": 5, "rookie_season": S - 5, "status": "ROSTER",
               "contract": contract(1_000_000, 1, signed=S), "contract_start": S}
    # Team 2: 1 IR LS (75 OVR) + 1 active LS (58 OVR) -> 64 active + 1 IR, sole active LS is still protected
    ir_ls = {"id": 9201, "team_id": 2, "pos": "LS", "group": "LS", "ovr": 75, "age": 28, "dev": "Normal",
             "yoe": 6, "rookie_season": S - 6, "status": "ROSTER", "ir": True,
             "contract": contract(1_000_000, 1, signed=S), "contract_start": S}
    act_ls = {"id": 9202, "team_id": 2, "pos": "LS", "group": "LS", "ovr": 58, "age": 25, "dev": "Normal",
              "yoe": 2, "rookie_season": S - 2, "status": "ROSTER",
              "contract": contract(1_000_000, 1, signed=S), "contract_start": S}
    lg["players"].update({9101: sole_ls, 9201: ir_ls, 9202: act_ls})

    ps_moves = te.plan_practice_squad(lg, "s")
    assert all(m["player_id"] not in (9101, 9202) for m in ps_moves)

    lg_cut = base_league(roster_size=te.ROSTER_LIMIT)
    lg_cut["players"][9101] = dict(sole_ls)
    cut_moves = te.plan_cutdown(lg_cut)
    assert all(m["player_id"] != 9101 for m in cut_moves)


def test_plan_waivers_pre_post_deadline_proration_and_released_deal_fallback():
    # Pre-deadline (week 5): vested veteran skips waivers; non-vested claimed with 14/18 prorated year-0 salary
    lg = base_league(roster_size=te.MAX_ACTIVE - 1)
    lg["target"] = S
    lg["week"] = 5
    vet = player(9991, None, "WR", 85, age=29, yoe=5, aav=2_000_000, start=S, status="FA")
    vet["contract"] = contract(2_000_000, 1, signed=S)
    vet["contract_start"] = S
    vet["from_team_id"] = 32
    young = player(9992, None, "WR", 84, age=24, yoe=2, aav=1_800_000, start=S, status="FA")
    young["contract"] = contract(1_800_000, 2, bonus=400_000, signed=S)
    young["contract_start"] = S
    young["from_team_id"] = 32
    lg["players"].update({9991: vet, 9992: young})
    moves, claims = te.plan_waivers(lg, [9991, 9992], "w")
    assert [m["player_id"] for m in by_kind(moves, "WAIVER_CLAIM")] == [9992]
    assert not [c for c in claims if c["player_id"] == 9991]
    claimed_c = by_kind(moves, "WAIVER_CLAIM")[0]["contract"]
    assert claimed_c["salary_by_year"][0] == te.prorate_salary(1_600_000, week=5)
    assert claimed_c["salary_by_year"][1] == 1_600_000
    assert claimed_c["bonus_by_year"] == [0, 0]

    # Post-deadline (week 19 playoffs): vested veteran goes through waivers with 1/18 prorated year-0 salary
    lg["week"] = 19
    moves_po, _ = te.plan_waivers(lg, [9991], "w")
    assert len(by_kind(moves_po, "WAIVER_CLAIM")) == 1
    assert by_kind(moves_po, "WAIVER_CLAIM")[0]["contract"]["salary_by_year"] == [te.prorate_salary(2_000_000, week=19)]

    # build_league falls back to RELEASED contract's team_id when player_seasons.team_id was cleared to None
    built = te.build_league(
        S, S, lg["teams"], lg["cap"],
        {9991: {"id": 9991, "team_id": None, "last_team_id": None, "pos": "WR", "group": "WR",
                "ovr": 85, "age": 29, "dev": "Normal", "yoe": 5, "rookie_season": S - 5, "released": True}},
        {9991: {"id": 1, "player_id": 9991, "team_id": 12, "season": S, "length": 1, "years_remaining": 1,
                "total_value": 2_000_000, "bonus": 0, "status": "RELEASED", "contract_type": "STANDARD",
                "guaranteed": 0, "signed_season": S, "signed_week": None, "last_restructure_season": None,
                "drafted_round": None, "years": {S: 2_000_000}}},
        FITS, week=18,
    )
    assert built["players"][9991]["from_team_id"] == 12
    assert built["players"][9991]["contract"] is not None


def test_street_offers_scales_to_cap_and_prorates(fake_fits):
    lg = base_league(roster_size=te.MAX_ACTIVE - 1)
    for p in lg["players"].values():
        if p["team_id"] == 1 and p["group"] == "WR":
            p["ovr"] = 50
    lg["players"][9901] = fa(9901, "WR", 76, age=25, yoe=2)
    lg["cap"] = {t: 300_000_000 for t in TEAMS}

    class StreetCur(FakeCursor):
        def __init__(self, src):
            super().__init__(src)
            self.offers = []

        def execute(self, sql, params=None):
            s = " ".join(sql.split())
            if s.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
                self._rows = []
            elif "FROM league_state" in s:
                self._rows = [(17,)]
            elif s.startswith("INSERT INTO contract_offers"):
                self.offers.append(params)
                self._rows = [(len(self.offers),)]
            elif s.startswith("UPDATE contract_offers"):
                self._rows = []
            elif "to_regclass('injuries')" in s:
                self._rows = [(False,)]
            else:
                super().execute(sql, params)

    cur = StreetCur(lg)
    offers, _ = te.street_offers(cur, S, "REGULAR_WEEK", "seed", week=17)
    assert offers
    assert all(o["total_value"] == te.prorated_minimum_salary(2, 300_000_000, week=17) for o in offers)


def test_plan_waivers_in_season_uses_max_active_excluding_ir():
    lg = base_league(roster_size=te.MAX_ACTIVE + 1)
    lg["target"] = S
    released_vet = player(9999, None, "WR", 82, age=28, yoe=5, aav=1_500_000, start=S, status="FA")
    released_vet["contract"] = contract(1_500_000, 2, signed=S)
    released_vet["contract_start"] = S
    released_vet["from_team_id"] = 32
    lg["players"][9999] = released_vet
    # Team 1: 62 active + 2 IR (64 total >= 63, but 62 < MAX_ACTIVE) -> claims without releasing
    t1_fillers = [p for p in lg["players"].values()
                  if p["team_id"] == 1 and p["status"] == "ROSTER" and p["ovr"] == 60]
    t1_fillers[0]["ir"] = True
    t1_fillers[1]["ir"] = True
    lg["teams"][1]["wins"], lg["teams"][1]["losses"] = 0, 16  # priority 1

    moves, _ = te.plan_waivers(lg, [9999], "w")
    assert [m["kind"] for m in moves] == ["WAIVER_CLAIM"] and moves[0]["team_id"] == 1

    # With 63 active + 1 IR on Team 1, claiming requires dropping a healthy non-IR non-starter (never the IR player)
    t1_fillers[1]["ir"] = False
    moves2, _ = te.plan_waivers(lg, [9999], "w")
    assert [m["kind"] for m in moves2] == ["WAIVER_CLAIM", "RELEASE"]
    assert moves2[1]["player_id"] != t1_fillers[0]["id"]


# ----------------------------------------------------------- rookie deals ----
def test_rookie_deals_from_the_scale():
    lg = base_league()
    drafted = [{"player_id": 70_000 + k, "team_id": 1 + k % 32, "overall_pick": k} for k in (1, 33, 224, 250)]
    drafted.append({"player_id": None, "team_id": 2, "overall_pick": 5})
    moves = te.plan_rookies(lg, drafted)
    assert [m["overall_pick"] for m in moves] == [1, 33, 224, 250]
    for m in moves:
        assert m["kind"] == "SIGN" and m["list"] == "Roster"
        assert m["contract"] == ce.rookie_contract(min(m["overall_pick"], ce.CBA["DRAFT_PICKS"]), T, CAP)
    assert moves[0]["round"] == 1 and moves[1]["round"] == 2


# ------------------------------------------------------------ determinism ----
def test_seeded_results_reproducible():
    pool = [fa(900 + i, g, 80 + i % 5) for i, g in enumerate(["QB", "WR", "CB", "EDGE"] * 4)]
    stars = [player(10 + i, 3, "EDGE", 88, age=26, yoe=6, aav=1_000_000, start=S - 2) for i in range(4)]
    young = [fa(2000 + i, "WR", 55 + i % 7, age=22, yoe=0) for i in range(60)]

    def run(seed):
        lg = base_league(pool + stars + young, wins={t: t % 9 for t in TEAMS})
        offers = te.plan_offers(lg, "FREE_AGENCY", 2, seed)
        strip = [{k: v for k, v in o.items() if k not in ("team", "market")} for o in offers]
        return (te.plan_resign(lg, seed), strip, te.plan_practice_squad(lg, seed),
                te.plan_waivers(lg, [10, 11], seed))

    assert run("abc") == run("abc")
    assert run("abc")[1] != run("xyz")[1]                   # the offer noise follows the seed


# ------------------------------------------------------- DB wrappers / fake ----
class FakeCursor:
    """Answers the engine's SELECTs from synthetic rows and records its INSERTs."""

    def __init__(self, lg, prospects=()):
        self.lg, self.prospects, self.inserts, self._rows, self._next_id = lg, prospects, [], [], 0
        self.contracts = {}
        for p in lg["players"].values():
            if p["contract"]:
                cid = 10_000 + p["id"]
                c = p["contract"]
                start = p["contract_start"]
                self.contracts[cid] = (p, {start + i: ce.cap_hit(c, i) for i in range(c["length"])})

    def execute(self, sql, params=None):
        self._rows = []
        if sql.lstrip().startswith("INSERT"):
            self.inserts.append((sql, params))
            self._next_id += 1
            self._rows = [(self._next_id,)]
        elif "FROM teams t" in sql:
            self._rows = [(t, x["abbr"], x["wins"], x["losses"], 50, x["direction"])
                          for t, x in self.lg["teams"].items()]
        elif "FROM team_cap_seasons" in sql:
            self._rows = [(t, S, cap) for t, cap in self.lg["cap"].items()]
        elif "FROM player_seasons ps" in sql:
            self._rows = [(p["id"], p["team_id"], p["pos"], p["ovr"], p["age"], p["dev"], p["yoe"], None)
                          for p in self.lg["players"].values()]
        elif "FROM player_contracts c" in sql:
            for cid, (p, _) in self.contracts.items():
                c = p["contract"]
                rem = c["length"] - (S - p["contract_start"])
                self._rows.append((cid, p["id"], p["team_id"], S, c["length"], rem,
                                   sum(c["salary_by_year"]) + sum(c["bonus_by_year"]), sum(c["bonus_by_year"]),
                                   "ACTIVE", c["contract_type"], 0, c["signed_season"], None, None,
                                   c["drafted_round"]))
        elif "FROM player_contract_years" in sql:
            self._rows = [(cid, y, h) for cid, (_, years) in self.contracts.items() for y, h in years.items()]
        elif "to_regclass('team_report_cards')" in sql:
            self._rows = [(0,)]                  # no report-card table here: facility_score stays None
        elif "FROM draft_prospects" in sql:
            self._rows = [(d["player_id"], d["team_id"], d["overall_pick"]) for d in self.prospects]
        else:
            raise AssertionError(f"unexpected SQL: {sql[:60]}")

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


@pytest.fixture
def fake_fits(monkeypatch):
    monkeypatch.setattr(te, "fetch_fits", lambda cur, season: FITS)


def test_fetch_league_statuses_and_contracts(fake_fits):
    src = base_league([fa(901, "QB", 80), player(902, 5, "WR", 55, yoe=0, status="PS"),
                       player(903, 6, "CB", 70, aav=3_000_000, length=3, start=S - 2, bonus=600_000)])
    lg = te.fetch_league(FakeCursor(src), S)
    assert lg["target"] == T and len(lg["teams"]) == 32
    assert lg["players"][901]["status"] == "FA" and lg["players"][902]["status"] == "PS"
    p = lg["players"][903]
    assert p["status"] == "ROSTER" and p["contract_start"] == S - 2 and te.end_season(p) == S
    assert [ce.cap_hit(p["contract"], i) for i in range(3)] == \
        [ce.cap_hit(src["players"][903]["contract"], i) for i in range(3)]


def test_public_functions_cover_32_teams_and_store_rows(fake_fits):
    pool = [fa(900 + i, g, 82) for i, g in enumerate(["QB", "WR", "CB", "EDGE", "OT", "S"] * 6)]
    young = [fa(2000 + i, "WR", 58, age=22, yoe=0) for i in range(400)]
    expiring = [player(5000 + t, t, "WR", 74, age=27, yoe=5, aav=900_000, start=S - 2) for t in TEAMS]
    src = base_league(pool + young + expiring, roster_size=67, wins={t: t % 13 for t in TEAMS})
    picks = [{"player_id": 70_000 + k, "team_id": (k - 1) % 32 + 1, "overall_pick": k} for k in range(1, 225)]

    cur = FakeCursor(src, picks)
    resign = te.resign_decisions(cur, S, "seed")
    assert {m["team_id"] for m in resign} == set(TEAMS)
    assert {m["kind"] for m in resign} <= {"CONTRACT", "TAG", "EXTENSION", "OPTION", "LET_GO"}

    cut = te.cutdown(cur, S, "seed")
    assert {m["team_id"] for m in cut} == set(TEAMS) and all(m["kind"] == "RELEASE" for m in cut)

    rookies = te.rookie_signings(cur, S)
    assert len(rookies) == 224 and {m["team_id"] for m in rookies} == set(TEAMS)

    ps = te.practice_squad(cur, S, "seed")
    assert {m["team_id"] for m in ps if m["kind"] == "SIGN"} == set(TEAMS)

    # offers: a team below the limit; cpu_offers stores every offer in contract_offers
    src2 = base_league(pool)
    cur2 = FakeCursor(src2)
    offers = te.cpu_offers(cur2, S, "FREE_AGENCY", 3, "seed")
    rows = [p for sql, p in cur2.inserts if "INSERT INTO contract_offers" in sql]
    assert offers and len(rows) == len(offers)
    assert {o["team_id"] for o in offers} == set(TEAMS)
    for o, r in zip(offers, rows):
        assert o["offer_id"] is not None
        assert r == (S, "FREE_AGENCY", 3, "FREE_AGENT", o["player_id"], o["team_id"], o["years"], o["total_value"],
                     o["bonus"], o["guaranteed"], "seed", None)      # week: the fake has no league_state

    # waivers: claims stored with awarded flags, one awarded per claimed non-vested player at cutdown (week=31)
    cur3 = FakeCursor(src2)
    released_ps = [p for p in src2["players"].values() if p["team_id"] == 1 and p["ovr"] == 75][:4]
    for p in released_ps[:2]:
        p["yoe"] = 1  # non-vested: subject to waivers at cutdown
    released = [p["id"] for p in released_ps]
    moves = te.waivers(cur3, S, 31, released, "seed")
    rows = [p for sql, p in cur3.inserts if "INSERT INTO waiver_claims" in sql]
    assert rows and all(r[0] == S and r[1] == 31 for r in rows)
    assert {r[2] for r in rows} == {p["id"] for p in released_ps[:2]}  # vested veterans exempt at cutdown
    for pid in {r[2] for r in rows}:
        assert sum(1 for r in rows if r[2] == pid and r[5]) == 1
    assert len(by_kind(moves, "WAIVER_CLAIM")) == len({r[2] for r in rows})


# ------------------------------------------- personality contract policy (U3) ----
from engines import personality_contract_context as pcc                                 # noqa: E402
from engines import personality_contract_policy as cp                                    # noqa: E402


def pinputs(pid, mode, traits=()):
    view = {"status": "stored", "origin": "generated", "sliders": {}, "traits": list(traits), "revision": 0,
            "persona_id": f"p-{pid}", "catalogue_version": "c", "core_version": "v", "view_version": "views-v2"}
    ctx = cp.neutral_context("mu:test", pid, {"season": S, "week": te.RESIGN_WEEK, "stage": "RESIGN"}, "b",
                             persona_id=f"p-{pid}", revision=0, team_ids=TEAMS)
    return {"view": view, "context": ctx, "policy": cp.trial_config(mode=mode)}


def star_league():
    stars = [player(10 + i, 3, "EDGE", 88, age=26, yoe=6, aav=1_000_000, start=S - 2) for i in range(6)]
    ext = player(5, 4, "CB", 82, age=25, yoe=4, aav=1_000_000, length=2, start=S, signed=S - 1, dev="Superstar")
    erfa = player(3, 2, "WR", 70, age=23, yoe=1, aav=900_000, length=2, start=S - 1)
    return base_league(stars + [ext, erfa]), [10 + i for i in range(6)] + [5, 3]


def fake_consent(status, counter=None):
    def ev(league, ctx, p, terms, *, contract_inputs, seed):
        return {"status": status, "counter": counter, "score": {"utility": 0.5}, "bar": 0.7, "trace": {},
                "offer": dict(terms, team_id=ctx["team_id"], player_id=p["id"])}
    return ev


@pytest.mark.parametrize("mode", ["off", "shadow"])
def test_off_and_shadow_keep_every_move_and_lottery(mode):
    lg, ids = star_league()
    base = te.plan_resign(lg, "seed-x")
    decisions = []
    got = te.plan_resign(lg, "seed-x", contract_inputs={i: pinputs(i, mode, ["MONEY_FIRST"]) for i in ids},
                         decisions=decisions)
    assert got == base
    assert (len(decisions) > 0) == (mode == "shadow")
    assert all(d["mode"] == "shadow" for d in decisions)


def test_active_resign_uses_player_consent_instead_of_lottery():
    lg, ids = star_league()
    decisions = []
    moves = {m["player_id"]: m for m in te.plan_resign(lg, "seed-x", contract_inputs={
        i: pinputs(i, "active") for i in ids}, decisions=decisions)}
    resign = [d for d in decisions if d["kind"] == "RESIGN"]
    assert {d["player_id"] for d in resign} == {10, 11}      # 12-15: asking price above their value (unchanged)
    for d in resign:
        m = moves[d["player_id"]]
        assert m["consent"] == d["status"]
        if d["status"] == "ACCEPT":
            assert m["kind"] in ("CONTRACT", "LET_GO") and "test the market" not in m["reason"]
    assert moves[3]["kind"] == "CONTRACT" and moves[3]["tender"] == "ERFA" and "consent" not in moves[3]


def test_active_reject_can_be_tagged_once_and_tag_is_not_consent(monkeypatch):
    monkeypatch.setattr(pcc, "evaluate_voluntary_contract", fake_consent("REJECT"))
    lg, ids = star_league()
    moves = te.plan_resign(lg, "s", contract_inputs={i: pinputs(i, "active") for i in ids})
    tags = by_kind(moves, "TAG")
    assert len(tags) == 1 and tags[0]["consent"] == "REJECT" and "turned down" in tags[0]["reason"]
    lets = [m for m in moves if m["kind"] == "LET_GO" and m.get("consent")]
    assert [m["player_id"] for m in lets] == [11] and lets[0]["reason"] == "turned down the re-sign offer"
    ext = [m for m in moves if m["player_id"] == 5]
    assert ext == []                                        # rejected extension: the original contract stands


def test_active_counter_signs_at_counter_when_team_still_values_it(monkeypatch):
    counter = {"years": 3, "total_value": 3_300_000, "bonus": 330_000, "guaranteed": 1_200_000}
    monkeypatch.setattr(pcc, "evaluate_voluntary_contract", fake_consent("COUNTER", counter))
    lg, ids = star_league()
    moves = {m["player_id"]: m for m in te.plan_resign(lg, "s", contract_inputs={i: pinputs(i, "active")
                                                                                 for i in ids})}
    m = moves[10]
    assert m["kind"] == "CONTRACT" and m["consent"] == "COUNTER" and m["reason"] == "re-signed at his counter"
    c = m["contract"]
    assert c["length"] == 3 and sum(c["salary_by_year"]) + sum(c["bonus_by_year"]) == 3_300_000
    assert sum(c["bonus_by_year"]) == 330_000
    e = moves[5]
    assert e["kind"] == "EXTENSION" and e["consent"] == "COUNTER"
    assert e["contract"]["length"] == 4 and e["contract"]["salary_by_year"][0] == 1_000_000


def test_active_counter_too_rich_lets_him_go(monkeypatch):
    counter = {"years": 5, "total_value": 900_000_000, "bonus": 0, "guaranteed": 0}
    monkeypatch.setattr(pcc, "evaluate_voluntary_contract", fake_consent("COUNTER", counter))
    lg, ids = star_league()
    moves = {m["player_id"]: m for m in te.plan_resign(lg, "s", contract_inputs={i: pinputs(i, "active")
                                                                                 for i in ids})}
    assert moves[10]["kind"] == "LET_GO" and moves[10]["consent"] == "COUNTER"
    assert 5 not in moves                                   # extension counter fails the surplus test


def test_extension_offer_terms_count_only_new_money():
    new = te.make_contract(5_000_000, 3, "STANDARD", T)
    t = te.extension_offer_terms({"id": 5}, new)
    assert t["years"] == 3 and t["total_value"] == 15_000_000 and t["salary_by_year"] == new["salary_by_year"]
    assert t["bonus"] == sum(new["bonus_by_year"]) and t["guaranteed"] == new["guaranteed"]


def test_evaluate_voluntary_contract_scores_through_shared_utility():
    lg, ids = star_league()
    ctx = te.contexts(lg)[3]
    p = lg["players"][10]
    terms = {"years": 3, "total_value": 30_000_000, "bonus": 3_000_000, "guaranteed": 12_000_000}
    ev = pcc.evaluate_voluntary_contract(lg, ctx, p, terms, contract_inputs=pinputs(10, "active", ["MONEY_FIRST"]),
                                         seed="s")
    assert ev["status"] in ("ACCEPT", "COUNTER", "REJECT") and "policy_explanation" in ev["score"]
    assert ev["offer"]["team_id"] == 3 and ev["trace"]["bar_base"] == ev["bar"]


def test_store_offers_dates_each_offer_with_the_league_week():
    """P5: an offer records the league week it was made in, which the REPORTER's move window reads."""
    class Cur:
        def __init__(self):
            self.inserts, self._row = [], None

        def execute(self, sql, params=None):
            if sql.startswith(("SAVEPOINT", "RELEASE", "ROLLBACK")):
                return
            if "FROM league_state" in sql:
                self._row = (17,)
            else:
                self.inserts.append(params)
                self._row = (1,)

        def fetchone(self):
            return self._row

    cur = Cur()
    offer = dict(stage="FREE_AGENCY", wave=1, kind="FREE_AGENT", player_id=1, team_id=1, years=2,
                 total_value=10, bonus=0, guaranteed=0)
    te.store_offers(cur, [offer], 2026, "seed")
    assert cur.inserts[0][-1] == 17 and offer["offer_id"] == 1


def test_league_state_week_is_contained_by_its_savepoint():
    """M-0107: a caught SQL error leaves a PostgreSQL transaction aborted, and the offer insert right after it would
    fail, so the read rolls back to its own savepoint."""
    class Cur:
        def __init__(self):
            self.sql = []

        def execute(self, sql, params=None):
            s = " ".join(str(sql).split())
            self.sql.append(s.upper())
            if "FROM LEAGUE_STATE" in s.upper():
                raise RuntimeError("no league_state")

        def fetchone(self):
            return None

    cur = Cur()
    assert te.league_state_week(cur) is None
    assert "ROLLBACK TO SAVEPOINT OFFER_WEEK" in cur.sql


# ------------------------------- the report card rides to the utility (P5-12) ----
from engines import report_card_engine as rce                                           # noqa: E402

CARD = {k: "A+" for k in rce.CATEGORIES}


def test_facility_grades_reads_each_teams_latest_card():
    class Cur:
        def __init__(self, installed=True, rows=()):
            self.installed, self.rows, self._one = installed, list(rows), None

        def execute(self, sql, params=None):
            self._one = (self.installed,) if "to_regclass" in sql else None

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self.rows

    grades = te.facility_grades(Cur(rows=[(3, "A+", "B", "C", "D", "F", "A-", "B+", "C-")]), S)
    assert set(grades[3]) == set(te.CARD_GRADE_COLS)
    assert grades[3]["team_travel"] == "F" and grades[3]["family_treatment"] == "A-"
    assert te.facility_grades(Cur(installed=False), S) == {}


def test_contexts_carry_the_report_card_grades():
    lg, _ids = star_league()
    lg["teams"][3]["facility_grades"] = dict(CARD)
    assert te.contexts(lg)[3]["facility_grades"] == CARD
    assert te.contexts(lg)[4]["facility_grades"] is None


def test_evaluate_voluntary_contract_passes_the_grades_into_the_utility():
    """P5-12: the categories reach the shared utility through the context, the way facility_score already does."""
    lg, _ids = star_league()
    ctx = te.contexts(lg)[3]
    ctx["facility_score"] = 0.75
    ctx["facility_grades"] = dict(CARD, team_travel="F-", family_treatment="F-")
    p, terms = lg["players"][10], {"years": 3, "total_value": 30_000_000, "bonus": 3_000_000,
                                   "guaranteed": 12_000_000}
    inp = pinputs(10, "active", ["LOYAL"])
    got = pcc.evaluate_voluntary_contract(lg, ctx, p, terms, contract_inputs=inp, seed="s")
    assert got["score"]["facility_sensitivity"]["reasons"] == ["persona_loyal_family_travel"]
    assert got["score"]["facility_persona"] == pytest.approx(0.50, abs=1e-6)
    ctx.pop("facility_grades")                     # the pre-P5 shape: composite only
    plain = pcc.evaluate_voluntary_contract(lg, ctx, p, terms, contract_inputs=inp, seed="s")
    assert "facility_sensitivity" not in plain["score"]
    assert plain["score"]["utility"] > got["score"]["utility"]


# ------------------------------- P5-12's wave wiring: plan_offers' team dicts get the grades ----
from engines import free_agency_engine as fae                                            # noqa: E402

BAD_TRAVEL = dict(CARD, team_travel="F-", family_treatment="F-")


def graded_league(pool, card=BAD_TRAVEL):
    """base_league with every team's report card present (the shape fetch_teams gives plan_offers)."""
    lg = base_league(pool)
    for t in TEAMS:
        lg["teams"][t]["facility_grades"] = dict(card)
    return lg


def strip_grades(offers):
    """The same offers as the parent commit built them (no facility input in the team dicts)."""
    return [dict(o, team={k: v for k, v in o["team"].items() if k != "facility_grades"}) for o in offers]


def projection(decision):
    return (decision["status"], decision["team_id"], decision["utility"], decision["counter"])


def test_plan_offers_and_market_needs_carry_the_grades_but_never_the_composite():
    """P5-12's missing input: the team dicts the wave (and the UDFA market) receive carry the report card's
    categories. The stored composite is deliberately left out - it would move the base S_org term, and with it
    every decision, with no contract policy at all."""
    lg = graded_league([fa(901, "WR", 82)])
    lg["teams"][2]["facility_grades"] = None
    offers = te.plan_offers(lg, "FREE_AGENCY", 3, "s")
    teams = {o["team_id"]: o["team"] for o in offers}
    assert teams[1]["facility_grades"] == BAD_TRAVEL and teams[2]["facility_grades"] is None
    assert {o["team_id"] for o in offers} >= {1, 2}
    assert all("facility_score" not in th for th in teams.values())
    needs = te.market_needs(lg)
    assert needs[1]["facility_grades"] == BAD_TRAVEL and needs[2]["facility_grades"] is None
    assert "facility_score" not in needs[1]


def test_the_grades_move_a_planned_offer_only_under_an_active_policy():
    """The acceptance: `plan_offers` -> `run_wave` is byte-identical with the contract policy off (and with a
    shadow one the decision is the base one), and an active policy's veteran family/travel weighting moves the
    same offer by exactly the F4 shift over the grades: 0.20 team weight x 0.30 facility share x (0.50 - 0.75)."""
    pool = [fa(901, "WR", 84, age=32)]
    offers = te.plan_offers(graded_league(pool), "FREE_AGENCY", 3, "s")
    bare = strip_grades(offers)
    assert offers and len(bare) == len(offers)

    def decide(os, inputs=None):
        return run_wave(pool, os, 3, "s", contract_inputs=inputs)[0]

    graded_plain, bare_plain = decide(offers), decide(bare)
    assert projection(graded_plain) == projection(bare_plain)            # no inputs: inert
    assert projection(decide(offers, {901: pinputs(901, "off", ["LOYAL"])})) == projection(bare_plain)
    assert projection(decide(offers, {901: pinputs(901, "shadow", ["LOYAL"])})) == projection(bare_plain)

    shift = fae.W_DEFAULT["team"] * fae.ORG_FACILITY_W * (0.50 - 0.75)
    active = decide(offers, {901: pinputs(901, "active", ["LOYAL"])})
    active_bare = decide(bare, {901: pinputs(901, "active", ["LOYAL"])})
    assert active["utility"] == pytest.approx(active_bare["utility"] + shift, abs=1e-4)
    assert active["utility"] < active_bare["utility"]                     # the F- travel/family card costs him
    # and the sensitivity is what produced it: the shadow alternative on the same offer is base + the shift,
    # which is the active utility
    shadow = decide(offers, {901: pinputs(901, "shadow", ["LOYAL"])})
    cand = [c for c in shadow["candidates"] if c["team_id"] == active["team_id"]][0]
    assert cand["policy"]["adjusted_utility"] == pytest.approx(cand["utility"] + shift, abs=1e-4)
    assert cand["policy"]["adjusted_utility"] == pytest.approx(active["utility"], abs=1e-6)


def test_a_high_ego_player_refuses_an_f_graded_team_through_the_planned_wave():
    """The Q2 refusal the wave path could not reach before: a planned offer from a carded team is refused by a
    high-ego player under an active policy, recorded on the decision - and never without the grades."""
    pool = [fa(901, "WR", 88)]
    offers = te.plan_offers(graded_league(pool, {k: "F" for k in rce.CATEGORIES}), "FREE_AGENCY", 3, "s")
    inp = pinputs(901, "active")
    inp["view"]["sliders"] = {"confidence": 9}
    d = run_wave(pool, offers, 3, "s", contract_inputs={901: inp})[0]
    assert d["status"] == "REJECT" and d["counter"] is None
    assert d["refusals"] and {r["reason"] for r in d["refusals"]} == {"facility_f_high_ego"}
    assert {r["team_id"] for r in d["refusals"]} == {o["team_id"] for o in offers}
    bare = run_wave(pool, strip_grades(offers), 3, "s", contract_inputs={901: inp})[0]
    assert "refusals" not in bare and bare["status"] != "REJECT"
    assert "refusals" not in run_wave(pool, offers, 3, "s")[0]


def test_market_needs_in_season_uses_active_list_excluding_ir():
    """FA fix 4: in season (target == season), market_needs gates on MAX_ACTIVE (63) excluding IR players,
    not the 65-man total contract count (which had 31/32 teams <= 0)."""
    lg = base_league(roster_size=te.ROSTER_LIMIT)
    lg["target"] = S
    # Team 1: 65 contracts, 3 on IR -> 62 active -> 1 active-list spot under MAX_ACTIVE=63.
    t1_players = [p for p in lg["players"].values() if p.get("team_id") == 1]
    for p in t1_players[:3]:
        p["ir"] = True
    # Team 2: 65 contracts, 0 on IR -> 65 active -> 0 spots.
    needs = te.market_needs(lg)
    assert needs[1]["roster_spots"] == 1
    assert needs[2]["roster_spots"] == 0
    # Offseason (target > season) keeps the 65-man ROSTER_LIMIT gate.
    lg_off = base_league(roster_size=te.ROSTER_LIMIT)
    assert te.market_needs(lg_off)[1]["roster_spots"] == 0


def test_materialize_market_offers_assigns_concrete_offer_indices():
    decisions = [
        {"player_id": 10, "team_id": 1, "offer_index": None, "status": "ACCEPT", "utility": 0.72,
         "counter": None, "offer": {"years": 1, "total_value": 1_200_000, "bonus": 0, "guaranteed": 0}},
        {"player_id": 11, "team_id": 2, "offer_index": None, "status": "REJECT", "utility": 0.41,
         "counter": None, "offer": {"years": 1, "total_value": 900_000, "bonus": 0, "guaranteed": 0}},
    ]
    offers, indexed = te.materialize_market_offers(decisions, "REGULAR_WEEK", "FREE_AGENT")
    assert len(offers) == 2 and len(indexed) == 2
    assert [d["offer_index"] for d in indexed] == [0, 1]
    assert all(o["stage"] == "REGULAR_WEEK" and o["wave"] is None and o["kind"] == "FREE_AGENT" for o in offers)
    assert all(d["offer_index"] is None for d in decisions)   # inputs left untouched


def test_ls_asking_price_and_resign_at_minimum_without_shifting_non_ls():
    lg = base_league()
    ls_exp = {"id": 9150, "team_id": 1, "pos": "LS", "group": "LS", "ovr": 85, "age": 37, "dev": "Star",
              "yoe": 12, "rookie_season": S - 12, "status": "ROSTER",
              "contract": contract(1_200_000, 1, signed=S), "contract_start": S}
    wr_exp = player(9151, 2, "WR", 82, age=26, yoe=4, aav=2_000_000, length=1, start=S)
    lg["players"].update({9150: ls_exp, 9151: wr_exp})
    lg["cap"][1] = 280_000_000

    assert te.asking_price(ls_exp, FITS["market"], te.accrued(ls_exp, lg), lg["cap"][1]) == ce.minimum_salary(13, 280_000_000)

    moves = te.plan_resign(lg, "ls-min-seed")
    ls_move = next(m for m in moves if m["player_id"] == 9150)
    assert ls_move["kind"] == "CONTRACT"
    assert ls_move["ask"] == ce.minimum_salary(13, 280_000_000)
    assert ls_move["years"] == 1
    assert ls_move["total_value"] == ls_move["ask"] * ls_move["years"]
    wr_move = next(m for m in moves if m["player_id"] == 9151)
    assert wr_move["contract"]["length"] == 2  # non-LS age 27 keeps ideal_years(27)=2

    # LOW-A: under-35 veteran LS gets 2-year minimum (never 4-year) in re-sign and free-agency offers
    lg2 = base_league()
    ls_young_vet = {"id": 9152, "team_id": 1, "pos": "LS", "group": "LS", "ovr": 78, "age": 31, "dev": "Star",
                    "yoe": 7, "rookie_season": S - 7, "status": "ROSTER",
                    "contract": contract(1_100_000, 1, signed=S), "contract_start": S}
    ls_fa_old = {"id": 9153, "team_id": None, "pos": "LS", "group": "LS", "ovr": 82, "age": 37, "dev": "Normal",
                 "yoe": 12, "rookie_season": S - 12, "status": "FA", "contract": None, "contract_start": None}
    ls_fa_mid = {"id": 9154, "team_id": None, "pos": "LS", "group": "LS", "ovr": 80, "age": 30, "dev": "Normal",
                 "yoe": 6, "rookie_season": S - 6, "status": "FA", "contract": None, "contract_start": None}
    lg2["players"].update({9152: ls_young_vet, 9153: ls_fa_old, 9154: ls_fa_mid})
    resign_moves = te.plan_resign(lg2, "ls-term-seed")
    ls_yv_move = next(m for m in resign_moves if m["player_id"] == 9152)
    assert ls_yv_move["years"] == 2
    assert ls_yv_move["contract"]["length"] == 2

    fa_offers = te.plan_offers(lg2, "FREE_AGENCY", 1, "ls-fa-seed")
    by_fa = {o["player_id"]: o for o in fa_offers}
    if 9153 in by_fa:
        assert by_fa[9153]["years"] == 1
    if 9154 in by_fa:
        assert by_fa[9154]["years"] <= 2
    assert te.offer_years(35, "LS") == 1
    assert te.offer_years(30, "LS") == 2
    assert te.offer_years(23, "LS") == 2
    assert te.offer_years(31, "WR") == 4


def test_lowb_ps_demotion_waiver_subject_offseason_vs_cutdown_and_in_season():
    # Offseason stops (RESIGN..UDFA) must NOT route non-vested PS demotions through waivers
    for wk in (te.OFFSEASON_START_WEEK, te.RESIGN_WEEK, 26, 29, 30):
        assert te.ps_demotion_waiver_subject(1, False, wk) is False
        assert te.ps_demotion_waiver_subject(5, False, wk) is False
    # Cutdown and Preseason (CUTDOWN_WEEK=31, PRESEASON=32, or omitted week in non-in-season): non-vested -> waivers
    for wk in (te.CUTDOWN_WEEK, te.ce.OFFSEASON_STAGE_WEEKS["PRESEASON"], None):
        assert te.ps_demotion_waiver_subject(1, False, wk) is True
        assert te.ps_demotion_waiver_subject(4, False, wk) is False
    # In-season: non-vested always waivers; vested exempt <= deadline (8), waivers > deadline
    assert te.ps_demotion_waiver_subject(1, True, 5) is True
    assert te.ps_demotion_waiver_subject(4, True, 5) is False
    assert te.ps_demotion_waiver_subject(4, True, 9) is True


def test_cutdown_waivers_exempts_vested_and_waives_non_vested():
    lg = base_league(roster_size=te.ROSTER_LIMIT - 1)
    lg["week"] = te.CUTDOWN_WEEK
    vet = player(9993, None, "WR", 84, age=29, yoe=5, aav=1_500_000, start=S, status="FA")
    vet["contract"] = contract(1_500_000, 2, signed=S)
    vet["contract_start"] = S
    vet["from_team_id"] = 32
    young = player(9994, None, "WR", 82, age=23, yoe=1, aav=1_200_000, start=S, status="FA")
    young["contract"] = contract(1_200_000, 2, signed=S)
    young["contract_start"] = S
    young["from_team_id"] = 32
    lg["players"].update({9993: vet, 9994: young})

    moves, claims = te.plan_waivers(lg, [9993, 9994], "cut-w")
    assert [m["player_id"] for m in by_kind(moves, "WAIVER_CLAIM")] == [9994]
    assert not [c for c in claims if c["player_id"] == 9993]


def test_low2_waivers_uses_released_week_not_claim_week():
    lg = base_league(roster_size=te.MAX_ACTIVE - 1)
    lg["target"] = S
    lg["week"] = 9  # post-deadline claim week
    vet_w8 = player(9995, None, "WR", 85, age=29, yoe=5, aav=1_500_000, start=S, status="FA")
    vet_w8["contract"] = contract(1_500_000, 1, signed=S)
    vet_w8["contract_start"] = S
    vet_w8["from_team_id"] = 32
    vet_w8["released_week"] = te.TRADE_DEADLINE_WEEK  # released in week 8 -> exempt even when processed in week 9

    vet_w9 = player(9996, None, "WR", 85, age=29, yoe=5, aav=1_500_000, start=S, status="FA")
    vet_w9["contract"] = contract(1_500_000, 1, signed=S)
    vet_w9["contract_start"] = S
    vet_w9["from_team_id"] = 32
    vet_w9["released_week"] = te.TRADE_DEADLINE_WEEK + 1  # released in week 9 -> subject to waivers
    lg["players"].update({9995: vet_w8, 9996: vet_w9})

    moves, claims = te.plan_waivers(lg, [9995, 9996], "w9")
    assert [m["player_id"] for m in by_kind(moves, "WAIVER_CLAIM")] == [9996]
    assert not [c for c in claims if c["player_id"] == 9995]


def test_low1_store_claims_clears_unwritten_attempts_only():
    class ClaimCur:
        def __init__(self, has_written=False):
            self.has_written = has_written
            self.claims = [(S, 18, 101, 1, 1, True)]
            self._rows = []

        def execute(self, sql, params=None):
            s = " ".join(sql.split())
            self._rows = []
            if s.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
                return
            if "to_regclass('league_office_runs')" in s:
                self._rows = [(True,)]
            elif s.startswith("DELETE FROM waiver_claims"):
                if not self.has_written:
                    self.claims = [c for c in self.claims if (c[0], c[1]) != (params[0], params[1])]
            elif s.startswith("INSERT INTO waiver_claims"):
                self.claims.append(params)

        def fetchone(self):
            return self._rows[0] if self._rows else None

    cur_fail_retry = ClaimCur(has_written=False)
    te.store_claims(cur_fail_retry, [{"player_id": 101, "team_id": 1, "priority": 1, "awarded": True}], S, 18)
    assert len(cur_fail_retry.claims) == 1

    cur_written = ClaimCur(has_written=True)
    te.store_claims(cur_written, [{"player_id": 102, "team_id": 2, "priority": 2, "awarded": True}], S, 18)
    assert len(cur_written.claims) == 2
