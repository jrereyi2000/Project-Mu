"""Free agency engine (docs/done/V2_CORE_BUILD_PLAN.md §2.4, U5). Synthetic dicts only: no database."""
import math

import pytest

from engines.contracts_engine import minimum_salary
from engines.free_agency_engine import (W_DEFAULT, acceptance, offer_utility, role_score, run_wave, street_market,
                                        udfa_market)
from engines.trade_value import worth

MARKET = {"b": 0.09, "a_league": math.log(3_000_000), "a": {"QB": math.log(6_000_000)}, "n": {}}
NEUTRAL_TEAM = {"team_id": 1, "win_pct": 0.5, "playoff_odds": 0.5, "popularity_index": 50}
CONTENDER = {"team_id": 2, "win_pct": 0.8, "playoff_odds": 0.9, "popularity_index": 80, "direction": "CONTEND"}
REBUILDER = {"team_id": 3, "win_pct": 0.25, "playoff_odds": 0.1, "popularity_index": 20, "direction": "REBUILD"}


def player(pid=1, group="WR", ovr=85, age=27, accrued=5):
    return {"id": pid, "group": group, "ovr": ovr, "age": age, "accrued_seasons": accrued}


def offer(p, team_id=1, mult=1.0, years=2, guar_share=0.4, depth=1, bonus_share=0.1):
    total = int(round(worth(p["ovr"], p["group"], MARKET) * mult * years))
    return {"team_id": team_id, "player_id": p["id"], "years": years, "total_value": total,
            "bonus": int(total * bonus_share), "guaranteed": int(total * guar_share), "projected_depth": depth}


def decide(o, p, team, in_season=False):
    return acceptance({"offer": o, "team": team, "market": MARKET}, p, in_season)


# ---------------------------------------------------------------- utility ----
def test_utility_parts_and_weights_sum():
    assert sum(W_DEFAULT.values()) == pytest.approx(1.0)
    p = player()
    u = offer_utility(offer(p), p, dict(NEUTRAL_TEAM, scheme_fit={1: 0.9}), MARKET)
    assert set(u) == {"utility", "financial", "opportunity", "contention", "scheme", "persona"}
    expected = (W_DEFAULT["money"] * u["financial"] + W_DEFAULT["role"] * u["opportunity"]
                + W_DEFAULT["team"] * u["contention"] + W_DEFAULT["scheme"] * u["scheme"])
    assert u["utility"] == pytest.approx(expected, abs=1e-3)
    assert u["scheme"] == 0.9 and u["opportunity"] == 1.0
    assert offer_utility(offer(p), p, NEUTRAL_TEAM, MARKET)["scheme"] == 0.5     # no fit given -> neutral


def test_more_money_scores_higher():
    p = player()
    lo = offer_utility(offer(p, mult=0.8), p, NEUTRAL_TEAM, MARKET)
    hi = offer_utility(offer(p, mult=1.2), p, NEUTRAL_TEAM, MARKET)
    assert hi["financial"] > lo["financial"] and hi["utility"] > lo["utility"]


def test_role_score_values():
    assert role_score(1, 70) == 1.0
    assert role_score(2, 70) == 0.65
    assert role_score(3, 70) == 0.3
    assert role_score(4, 85) < 0.3                                                 # 80+ treats backup as severe


def test_projected_depth_from_team_overrides_offer():
    p = player()
    team = dict(NEUTRAL_TEAM, projected_depth={1: 3})
    assert offer_utility(offer(p, depth=1), p, team, MARKET)["opportunity"] < 0.3


# ------------------------------------------------------- starter vs backup ----
def test_star_rejects_backup_without_premium_accepts_with_one():
    p = player(ovr=85)
    assert decide(offer(p, depth=1), p, NEUTRAL_TEAM) == ("ACCEPT", None)
    assert decide(offer(p, depth=3), p, NEUTRAL_TEAM) == ("REJECT", None)
    assert decide(offer(p, mult=1.6, depth=3), p, NEUTRAL_TEAM)[0] == "ACCEPT"


def test_non_star_backup_is_not_auto_rejected():
    p = player(ovr=68)
    status, _ = decide(offer(p, mult=1.3, depth=3), p, NEUTRAL_TEAM)
    assert status in ("ACCEPT", "COUNTER")


# --------------------------------------------------------------- contention ----
def test_contender_discount_and_rebuilder_tax():
    p = player(ovr=85)
    o = offer(p, mult=0.8)
    uc = offer_utility(dict(o, team_id=2), p, CONTENDER, MARKET)
    ur = offer_utility(dict(o, team_id=3), p, REBUILDER, MARKET)
    assert uc["contention"] > ur["contention"] and uc["utility"] > ur["utility"]
    assert decide(dict(o, team_id=2), p, CONTENDER)[0] == "ACCEPT"
    status, counter = decide(dict(o, team_id=3), p, REBUILDER)
    assert status == "COUNTER"
    assert counter["total_value"] / counter["years"] > o["total_value"] / o["years"]   # the rebuilder pays more
    assert set(counter) == {"years", "total_value", "bonus", "guaranteed"}


def test_lowball_is_rejected():
    p = player(ovr=85)
    assert decide(offer(p, mult=0.3), p, REBUILDER) == ("REJECT", None)


# --------------------------------------------------------------- guarantees ----
def test_guaranteed_ratio_matters_more_for_veterans():
    vet, young = player(ovr=80, age=32), player(ovr=80, age=25)

    def delta(p):
        lo = offer_utility(offer(p, years=3, guar_share=0.05, bonus_share=0.0), p, NEUTRAL_TEAM, MARKET)
        hi = offer_utility(offer(p, years=3, guar_share=0.6, bonus_share=0.0), p, NEUTRAL_TEAM, MARKET)
        return hi["financial"] - lo["financial"]

    assert delta(vet) > delta(young) > 0


def test_veteran_penalises_backloaded_non_guaranteed():
    vet = player(ovr=80, age=32)
    flat = offer(vet, years=4, guar_share=0.1, bonus_share=0.0)
    back = dict(flat, salary_by_year=[1, 1, 4, 6])
    flat = dict(flat, salary_by_year=[3, 3, 3, 3])
    assert (offer_utility(back, vet, NEUTRAL_TEAM, MARKET)["financial"]
            < offer_utility(flat, vet, NEUTRAL_TEAM, MARKET)["financial"])


def test_term_fit_by_age():
    vet, prime = player(age=32), player(age=25)
    v1 = offer_utility(offer(vet, years=1), vet, NEUTRAL_TEAM, MARKET)["financial"]
    v4 = offer_utility(offer(vet, years=4), vet, NEUTRAL_TEAM, MARKET)["financial"]
    p2 = offer_utility(offer(prime, years=2), prime, NEUTRAL_TEAM, MARKET)["financial"]
    p5 = offer_utility(offer(prime, years=5), prime, NEUTRAL_TEAM, MARKET)["financial"]
    assert v4 > v1 and p2 > p5


# ------------------------------------------------------------------ persona ----
def test_persona_term_zero_and_argument_ignored():
    p = player()
    o = offer(p)
    base = offer_utility(o, p, NEUTRAL_TEAM, MARKET)
    with_persona = offer_utility(o, p, NEUTRAL_TEAM, MARKET, persona={"traits": ["Ring Chaser", "Ego"]})
    assert base["persona"] == 0.0 and with_persona == base


# -------------------------------------------------------------------- waves ----
def wave_fixture(n=40):
    players = [player(pid=i, ovr=60 + (i % 35), age=24 + i % 10) for i in range(1, n + 1)]
    offers = []
    for p in players:
        for t in (10, 11, 12):                     # identical bids: the seed breaks the ties
            o = offer(p, team_id=t, mult=1.1, years=3, guar_share=0.5)
            o["team"] = {"team_id": t, "win_pct": 0.5, "playoff_odds": 0.5, "popularity_index": 50}
            o["market"] = MARKET
            offers.append(o)
    return players, offers


def test_wave_reproducible_and_seed_sensitive():
    players, offers = wave_fixture()
    a = run_wave(players, offers, 3, "fa:2037:w3")
    b = run_wave(players, offers, 3, "fa:2037:w3")
    c = run_wave(players, offers, 3, "fa:2037:other")
    assert a == b
    assert [(d["player_id"], d["team_id"]) for d in a] != [(d["player_id"], d["team_id"]) for d in c]


def test_wave_one_decision_per_player_and_tiers():
    players, offers = wave_fixture()
    for wave in (1, 2, 3):
        out = run_wave(players, offers, wave, "s")
        ids = [d["player_id"] for d in out]
        assert len(ids) == len(set(ids))
        for d in out:
            assert offers[d["offer_index"]] is d["offer"] and d["offer"]["player_id"] == d["player_id"]
            assert d["status"] in ("ACCEPT", "REJECT", "COUNTER")
    ovr = {p["id"]: p["ovr"] for p in players}
    assert all(ovr[d["player_id"]] >= 85 for d in run_wave(players, offers, 1, "s"))
    assert all(ovr[d["player_id"]] >= 75 for d in run_wave(players, offers, 2, "s"))
    assert len(run_wave(players, offers, 3, "s")) == len(players)


def test_wave_star_takes_starter_role_over_richer_backup():
    p = player(pid=7, ovr=88)
    backup = dict(offer(p, team_id=20, mult=1.3, depth=3), team=NEUTRAL_TEAM, market=MARKET)
    starter = dict(offer(p, team_id=21, mult=1.0, depth=1), team=NEUTRAL_TEAM, market=MARKET)
    out = run_wave([p], [backup, starter], 1, "x")
    assert out[0]["team_id"] == 21 and out[0]["status"] == "ACCEPT"


# ---------------------------------------------------------- street and UDFA ----
NEEDS = {
    1: {"needs": {"WR": 5.0}, "starter_ovr": {"WR": 70}, "win_pct": 0.6},
    2: {"needs": [{"group": "CB", "score": 8.0}, {"group": "WR", "score": 2.0}], "starter_ovr": {"WR": 78, "CB": 66}},
    3: {"needs": {"LB": 3.0}, "starter_ovr": {"LB": 60}, "roster_spots": 0},
}


def test_street_market_sane_signings():
    fas = [player(pid=100 + i, group=g, ovr=o, age=29, accrued=a)
           for i, (g, o, a) in enumerate([("WR", 72, 6), ("WR", 64, 2), ("CB", 67, 4), ("LB", 75, 7),
                                          ("TE", 70, 3)])]
    out = street_market(fas, NEEDS, "street:2037:5")
    assert out == street_market(fas, NEEDS, "street:2037:5")
    signed = [d for d in out if d["status"] == "ACCEPT"]
    assert signed
    groups = {p["id"]: p for p in fas}
    per_team = {}
    for d in out:
        p = groups[d["player_id"]]
        assert d["offer"]["years"] == 1 and d["offer"]["total_value"] == minimum_salary(p["accrued_seasons"])
        assert p["group"] in ("WR", "CB")               # LB team has no spots, nobody needs a TE
    for d in signed:
        per_team[d["team_id"]] = per_team.get(d["team_id"], 0) + 1
    assert all(n <= 1 for n in per_team.values())
    assert len({d["player_id"] for d in out}) == len(out)
    top_wr = next(d for d in signed if d["player_id"] == 100)
    assert top_wr["team_id"] == 1                       # he starts on team 1 (72 >= 70), backs up on team 2


def test_udfa_market_rookie_minimum_and_role():
    prospects = [player(pid=200 + i, group=g, ovr=o, age=22, accrued=0)
                 for i, (g, o) in enumerate([("CB", 68), ("WR", 71), ("WR", 58), ("CB", 55), ("CB", 54),
                                             ("CB", 53), ("TE", 60)])]
    out = udfa_market(prospects, NEEDS, "udfa:2037")
    assert out == udfa_market(prospects, NEEDS, "udfa:2037")
    assert len({d["player_id"] for d in out}) == len(out)
    per_team = {}
    for d in out:
        o = d["offer"]
        assert o["years"] == 3 and o["total_value"] >= 3 * minimum_salary(0)
        assert o["guaranteed"] == o["bonus"] <= 100_000
        if d["status"] == "ACCEPT":
            per_team[d["team_id"]] = per_team.get(d["team_id"], 0) + 1
    assert all(n <= 3 for n in per_team.values()) and per_team
    assert all(d["player_id"] != 206 for d in out)      # nobody needs a TE
    cb = next(d for d in out if d["player_id"] == 200)
    assert cb["status"] == "ACCEPT" and cb["team_id"] == 2   # starts at CB on team 2


# ------------------------------------------- personality contract policy (U3) ----
from engines import personality_contract_policy as cp                                    # noqa: E402
from engines.free_agency_engine import canonical_offer_order                            # noqa: E402

CORE = ("player_id", "team_id", "offer_index", "status", "utility", "counter")


def pview(traits, pid=1):
    return {"status": "stored", "origin": "generated", "sliders": {}, "traits": list(traits), "revision": 0,
            "persona_id": f"p-{pid}", "catalogue_version": "c", "core_version": "v", "view_version": "views-v2"}


def pctx(pid=1, team_ids=(1, 2, 3, 10, 11, 12), secure=True, established=True):
    c = cp.neutral_context("mu:test", pid, {"season": 2036, "week": 25, "stage": "FREE_AGENCY"}, "b1",
                           persona_id=f"p-{pid}", revision=0, team_ids=team_ids)
    c["career"]["established"], c["security"]["secure"] = established, secure
    c["security"]["through_season"] = 2035
    return c


def inputs(traits, mode, pid=1, **kw):
    return {"view": pview(traits, pid), "context": pctx(pid, **kw), "policy": cp.trial_config(mode=mode)}


def core(decisions):
    return [{k: d[k] for k in CORE} for d in decisions]


def test_policy_off_or_absent_is_the_exact_original():
    p = player()
    o = offer(p)
    inp = inputs(["MONEY_FIRST"], "off")
    base = offer_utility(o, p, NEUTRAL_TEAM, MARKET)
    assert offer_utility(o, p, NEUTRAL_TEAM, MARKET, inp["view"], contract_context=inp["context"],
                         policy=inp["policy"]) == base
    players, offers = wave_fixture()
    off = {q["id"]: inputs(["MONEY_FIRST"], "off", q["id"]) for q in players}
    assert run_wave(players, offers, 3, "s", contract_inputs=off) == run_wave(players, offers, 3, "s")


def test_shadow_keeps_baseline_decisions_and_records_the_alternative():
    players, offers = wave_fixture(12)
    shadow = {q["id"]: inputs(["MONEY_FIRST"], "shadow", q["id"]) for q in players}
    a = run_wave(players, offers, 3, "s", contract_inputs=shadow)
    assert core(a) == core(run_wave(players, offers, 3, "s"))
    d = a[0]
    assert d["policy_mode"] == "shadow" and len(d["candidates"]) == 3
    c = d["candidates"][0]
    assert c["policy"]["applied"] is False and c["policy"]["capped_delta"] != 0
    assert c["raw_utility"] == c["utility"] and "shadow" in c["trace"]
    assert {"choice_draw", "noisy_score", "rank", "trace"} <= set(c)


def test_active_money_first_takes_richer_offer_over_contender():
    p = player(ovr=78)
    rich = dict(offer(p, team_id=3, mult=1.4, years=3), team=REBUILDER, market=MARKET)
    ring = dict(offer(p, team_id=2, mult=1.0, years=3), team=CONTENDER, market=MARKET)
    base = run_wave([p], [rich, ring], 3, "z")[0]
    money = run_wave([p], [rich, ring], 3, "z", contract_inputs={1: inputs(["MONEY_FIRST"], "active")})[0]
    assert base["team_id"] == 2 and money["team_id"] == 3
    c = [x for x in money["candidates"] if x["team_id"] == 3][0]
    assert c["utility"] == round(c["raw_utility"] + c["policy"]["capped_delta"], 4) or abs(
        c["utility"] - (c["raw_utility"] + c["policy"]["capped_delta"])) < 1e-4


def test_active_utility_and_signed_persona_part():
    p = player()
    o = offer(p, mult=1.4)
    inp = inputs(["MONEY_FIRST"], "active")
    s = offer_utility(o, p, REBUILDER, MARKET, inp["view"], contract_context=inp["context"], policy=inp["policy"])
    assert s["persona"] > 0 and s["utility"] > s["base_utility"]
    assert s["policy_explanation"]["applied"] is True and s["policy_explanation"]["fingerprint"]


def test_counters_use_the_same_frozen_context():
    p = player(ovr=80)
    o = offer(p, mult=0.7, years=2)
    base = acceptance({"offer": o, "team": REBUILDER, "market": MARKET}, p, False)
    inp = inputs(["MONEY_FIRST"], "active")
    trace = {}
    adj = acceptance({"offer": o, "team": REBUILDER, "market": MARKET}, p, False, persona=inp["view"],
                     contract_context=inp["context"], policy=inp["policy"], trace=trace)
    assert base[0] == "COUNTER" and adj[0] in ("COUNTER", "ACCEPT")
    if adj[0] == "COUNTER":
        assert adj[1]["total_value"] <= base[1]["total_value"]
        assert trace["counter_attempts"] and "counter_clearing_step" in trace


def test_stale_score_cannot_authorize_acceptance():
    p = player(ovr=80)
    o = offer(p, mult=0.7)
    inp = inputs([], "active")                     # no contract trait: the fresh utility stays below the bar
    forged = dict(offer_utility(o, p, REBUILDER, MARKET), utility=0.99)
    trace = {}
    status, _ = acceptance({"offer": o, "team": REBUILDER, "market": MARKET, "score": forged}, p, False,
                           persona=inp["view"], contract_context=inp["context"], policy=inp["policy"], trace=trace)
    assert status != "ACCEPT" and trace["stale_score"] is True


def test_hard_backup_rejection_survives_any_delta():
    p = player(ovr=88)
    o = offer(p, mult=1.4, depth=3)
    inp = inputs(["MONEY_FIRST"], "active")
    trace = {}
    assert acceptance({"offer": o, "team": NEUTRAL_TEAM, "market": MARKET}, p, False, persona=inp["view"],
                      contract_context=inp["context"], policy=inp["policy"], trace=trace) == ("REJECT", None)
    assert trace["hard_rejection"] == "star_backup_role"


def test_street_and_udfa_accept_inputs_and_stay_neutral_when_off():
    fas = [player(pid=100 + i, group="WR", ovr=60 + i, age=29, accrued=4) for i in range(5)]
    off = {q["id"]: inputs([], "off", q["id"], team_ids=(1, 2, 3)) for q in fas}
    assert street_market(fas, NEEDS, "st", contract_inputs=off) == street_market(fas, NEEDS, "st")
    assert udfa_market(fas, NEEDS, "ud", contract_inputs=off) == udfa_market(fas, NEEDS, "ud")
    on = {q["id"]: inputs(["MONEY_FIRST"], "active", q["id"], team_ids=(1, 2, 3)) for q in fas}
    out = street_market(fas, NEEDS, "st", contract_inputs=on)
    assert out and all(d["policy_mode"] == "active" and d["offer_index"] is None for d in out)


def test_canonical_order_makes_retries_identical_and_order_stays_significant():
    players, offers = wave_fixture()
    rev = list(reversed(offers))
    a = core(run_wave(players, canonical_offer_order(offers), 3, "s"))
    b = core(run_wave(players, canonical_offer_order(rev), 3, "s"))
    assert [(d["player_id"], d["team_id"], d["status"]) for d in a] == \
        [(d["player_id"], d["team_id"], d["status"]) for d in b]
    plain = run_wave(players, offers, 3, "s")
    flipped = run_wave(players, rev, 3, "s")
    # documented: index-seeded choice noise keeps raw offer order significant (no permutation invariance)
    assert [(d["player_id"], d["team_id"]) for d in plain] != [(d["player_id"], d["team_id"]) for d in flipped]


# ------------------------------------------------- counter_options (agent loops U2) ----
def test_counter_options_first_equals_counter_and_all_clear_in_order():
    from engines.free_agency_engine import _counter, accept_bar, counter_options
    p = player(ovr=85)
    o = dict(offer(p, mult=0.8), team_id=3)
    bar = accept_bar(p, False)
    opts = counter_options(o, p, REBUILDER, MARKET, bar)
    assert 1 <= len(opts) <= 3
    assert opts[0] == _counter(o, p, REBUILDER, MARKET, bar)
    totals = [c["total_value"] for c in opts]
    assert totals == sorted(totals) and len(set(totals)) == len(totals)
    for c in opts:
        assert set(c) == {"years", "total_value", "bonus", "guaranteed"}
        assert offer_utility(dict(o, **c), p, REBUILDER, MARKET)["utility"] >= bar
    assert len(counter_options(o, p, REBUILDER, MARKET, bar, k=5)) >= len(opts)
    assert counter_options(offer(p, mult=0.3), p, REBUILDER, MARKET, bar) == []
    assert _counter(offer(p, mult=0.3), p, REBUILDER, MARKET, bar) is None


def test_counter_options_leave_acceptance_unchanged():
    p = player(ovr=85)
    o = dict(offer(p, mult=0.8), team_id=3)
    status, counter = decide(o, p, REBUILDER)
    from engines.free_agency_engine import accept_bar, counter_options
    assert status == "COUNTER" and counter == counter_options(o, p, REBUILDER, MARKET, accept_bar(p, False))[0]


# ------------------------------------- facility personality sensitivities (P5-12) ----
# docs/FOLLOW_UPS.md #43 / NFLPA_REPORT_CARD_PLAN §2.2: a veteran's (or LOYAL player's) family/travel weighting,
# the high-ego -0.05 room penalty, and the Q2 refusal of an F-graded facility team. Every one is read from the
# contract policy's persona view, and every one leaves the pre-P5 arithmetic untouched when it does not fire.
from engines import free_agency_engine as fae                                          # noqa: E402
from engines import report_card_engine as rce                                            # noqa: E402

GOOD = {k: "A+" for k in rce.CATEGORIES}


def ego_view(confidence=None, traits=(), pid=1):
    """The core's contracts feature view with a real confidence slider (the ego input)."""
    v = stored_view(traits, pid)
    if confidence is not None:
        v["sliders"] = {"confidence": confidence}
    return v


def stored_view(traits, pid=1):
    return {"status": "stored", "origin": "generated", "sliders": {}, "traits": list(traits), "revision": 0,
            "persona_id": f"p-{pid}", "catalogue_version": "c", "core_version": "v", "view_version": "views-v2"}


def facility_team(fac=0.75, **grades):
    """A team carrying the report card: the composite and the eight category grades (what a #debug/DB caller has)."""
    g = dict(GOOD)
    g.update(grades)
    return dict(NEUTRAL_TEAM, facility_score=fac, facility_grades=g)


def active(confidence=None, traits=(), mode="active", pid=1):
    v = ego_view(confidence, traits, pid)
    return v, {"view": v, "context": pctx(pid), "policy": cp.trial_config(mode=mode)}


def score(p, team, view=None, policy=None, context=None, **offer_kw):
    o = offer(p, **offer_kw)
    return offer_utility(o, p, team, MARKET, view, contract_context=context, policy=policy)


def test_facility_weights_upweight_family_and_travel_for_veterans_and_loyal_players():
    assert fae.FAMILY_TRAVEL_W == 0.25
    assert (fae.FACILITY_WEIGHTS_PERSONAL["team_travel"], fae.FACILITY_WEIGHTS_PERSONAL["family_treatment"]) == (0.25, 0.25)
    assert sum(fae.FACILITY_WEIGHTS_PERSONAL.values()) == pytest.approx(1.0)
    # the other six keep their ratios (2/3 of the baseline), so the composite stays a [0, 1] weighted mean
    assert fae.FACILITY_WEIGHTS_PERSONAL["weight_room"] == pytest.approx(rce.FACILITY_WEIGHTS["weight_room"] * 2 / 3)
    veteran, young, loyal = player(age=32), player(age=25), player(age=25)
    assert fae.facility_weights(ego_view(5), veteran) == fae.FACILITY_WEIGHTS_PERSONAL
    assert fae.facility_weights(ego_view(5, ["LOYAL"]), loyal) == fae.FACILITY_WEIGHTS_PERSONAL
    assert fae.facility_weights(ego_view(5, ["MONEY_FIRST"]), young) == rce.FACILITY_WEIGHTS


def test_veteran_family_travel_upweighting_moves_the_utility():
    """A bad travel/family card: a veteran weighs it at 0.25 each, so the same offer scores lower for him."""
    team = facility_team(0.75, team_travel="F-", family_treatment="F-")
    vet, young = player(age=32), player(age=25)
    view, inp = active(None, ())
    vet_score = score(vet, team, inp["view"], inp["policy"], inp["context"])
    young_score = score(young, team, inp["view"], inp["policy"], inp["context"])
    plain_team = dict(NEUTRAL_TEAM, facility_score=0.75)                 # no grades: no sensitivity
    vet_plain = score(vet, plain_team, inp["view"], inp["policy"], inp["context"])
    # baseline composite 0.15+0.15+0.15+0.10+0+0+0.10+0.10 = 0.75; personalised 0.10*3 + 0.0667*3 = 0.50
    assert vet_score["facility_sensitivity"]["weights_personalised"] is True
    assert vet_score["facility_sensitivity"]["reasons"] == ["persona_veteran_family_travel"]
    assert vet_score["facility_persona"] == pytest.approx(0.50, abs=1e-6)
    assert vet_score["utility"] == pytest.approx(vet_plain["utility"] + 0.20 * 0.30 * (0.50 - 0.75), abs=1e-3)
    assert vet_score["utility"] < young_score["utility"]
    assert "facility_persona" not in young_score and "facility_sensitivity" not in young_score
    # the LOYAL trait reaches the same weighting without the age
    _view, loyal_inp = active(None, ["LOYAL"])
    loyal = score(young, team, loyal_inp["view"], loyal_inp["policy"], loyal_inp["context"])
    assert loyal["facility_sensitivity"]["reasons"] == ["persona_loyal_family_travel"]
    assert loyal["facility_persona"] == pytest.approx(0.50, abs=1e-6)


def test_high_ego_takes_a_flat_minus_point_zero_five_in_a_bad_room():
    high = player(age=25)
    team = facility_team(0.75, locker_room="D")            # "Locker Room ... grade D or below"
    assert fae.persona_ego(ego_view(9)) == 90.0 and fae.high_ego(ego_view(9)) and not fae.high_ego(ego_view(8))
    inp = active(9, ())[1]
    penalised = score(high, team, inp["view"], inp["policy"], inp["context"])
    plain = score(high, dict(NEUTRAL_TEAM, facility_score=0.75), inp["view"], inp["policy"], inp["context"])
    assert fae.EGO_PENALTY == 0.05
    assert penalised["facility_penalty"] == pytest.approx(-0.05)
    assert penalised["facility_sensitivity"]["reasons"] == ["high_ego_room_penalty"]
    assert penalised["utility"] == pytest.approx(plain["utility"] - 0.05, abs=1e-6)
    # ego 80 is not high ego; a C- room is above the D-or-below line
    assert "facility_penalty" not in score(high, team, *active(8, ())[1:])
    assert "facility_penalty" not in score(high, facility_team(0.75, locker_room="C-"), *active(9, ())[1:])


def test_q2_high_ego_refuses_an_f_graded_facility_team():
    """The refusal wins over the money and over any counter, and it is recorded, never a silent drop."""
    star = player(ovr=85, age=25)
    team = facility_team(0.18, **{k: "F" for k in rce.CATEGORIES})       # score_to_grade(0.18) == "F"
    view, inp = active(9, ())
    o = offer(star, mult=2.0)                                            # a huge offer: money does not buy him
    trace = {}
    status, counter = acceptance({"offer": o, "team": team, "market": MARKET}, star, False,
                                 persona=inp["view"], contract_context=inp["context"], policy=inp["policy"],
                                 trace=trace)
    assert (status, counter) == ("REJECT", None)
    assert trace["refusal"] == "facility_f_high_ego"
    assert trace["facility_sensitivity"]["refusal"] is True
    # without the policy (or at ego 80) the same offer is not refused
    assert acceptance({"offer": o, "team": team, "market": MARKET}, star, False)[0] == "ACCEPT"
    _v, low = active(8, ())
    assert acceptance({"offer": o, "team": team, "market": MARKET}, star, False, persona=low["view"],
                      contract_context=low["context"], policy=low["policy"])[0] == "ACCEPT"


def test_q2_refusal_is_recorded_on_the_wave_decision_and_he_signs_elsewhere():
    star = player(pid=1, ovr=88, age=25)
    bad = dict(offer(star, team_id=30, mult=2.0), team=facility_team(0.18, **{k: "F" for k in rce.CATEGORIES}),
               market=MARKET)
    good = dict(offer(star, team_id=31, mult=1.3), team=facility_team(0.95), market=MARKET)
    view, inp = active(9, ())
    out = run_wave([star], [bad, good], 1, "q2", contract_inputs={1: inp})
    d = out[0]
    assert d["status"] == "ACCEPT" and d["team_id"] == 31
    assert d["refusals"] == [{"offer_index": 0, "team_id": 30, "reason": "facility_f_high_ego"}]
    refused = [c for c in d["candidates"] if c["team_id"] == 30][0]
    assert refused["status"] == "REJECT" and refused["trace"]["refusal"] == "facility_f_high_ego"
    # a plain wave (no contract inputs) records no refusals and can sign the F team
    plain = run_wave([star], [bad, good], 1, "q2")[0]
    assert "refusals" not in plain


def test_off_missing_profile_or_no_grades_is_byte_identical_to_today():
    """The regression guard: nothing fires without an active policy, a stored profile, or the grades."""
    p = player(age=32)
    team = facility_team(0.75, team_travel="F-", family_treatment="F-", locker_room="D")
    plain = score(p, team)
    assert "facility_sensitivity" not in plain and plain["facility"] == pytest.approx(0.75)
    # 1. policy off (the pre-P5 path): exactly the plain result
    _view, off_inp = active(9, ["LOYAL"], mode="off")
    assert score(p, team, off_inp["view"], off_inp["policy"], off_inp["context"]) == plain
    # 2. no policy at all
    assert score(p, team, ego_view(9, ["LOYAL"])) == plain
    # 3. a persona with no profile (the core's explicit missing view) under an active policy
    missing = dict(ego_view(9, ["LOYAL"]), status="missing")
    _v, inp = active(9, ["LOYAL"])
    with_missing = score(p, team, missing, inp["policy"], inp["context"])
    without_grades = score(p, dict(NEUTRAL_TEAM, facility_score=0.75), missing, inp["policy"], inp["context"])
    # the grades are an input, so the receipt fingerprint differs; every number is the same
    assert with_missing.pop("policy_explanation").pop("fingerprint")
    assert without_grades.pop("policy_explanation").pop("fingerprint")
    assert with_missing == without_grades
    # 4. the categories are the input (P5-12's wave wiring hands these); a composite alone is not, and a card whose
    #    grades all match gives the same composite either way, so nothing moves
    assert "facility_sensitivity" not in score(p, dict(NEUTRAL_TEAM, facility_score=0.75), inp["view"],
                                               inp["policy"], inp["context"])
    grades_only = score(p, dict(NEUTRAL_TEAM, facility_grades=GOOD), inp["view"], inp["policy"], inp["context"])
    assert grades_only["facility_sensitivity"]["weights_personalised"] is True
    assert grades_only["facility_sensitivity"]["reasons"] == ["persona_loyal_family_travel",
                                                              "persona_veteran_family_travel"]
    bare = score(p, dict(NEUTRAL_TEAM), inp["view"], inp["policy"], inp["context"])
    assert grades_only["utility"] == bare["utility"]
    # 5. a neutral player (no ego, no loyalty, no veteran age) on a graded team: the baseline weights stand
    _nv, neutral_inp = active(5, ["MONEY_FIRST"])
    neutral = score(player(age=25), team, neutral_inp["view"], neutral_inp["policy"], neutral_inp["context"])
    assert "facility_sensitivity" not in neutral and neutral["facility"] == pytest.approx(0.75)


def test_shadow_records_the_sensitivities_without_changing_a_decision():
    star = player(pid=1, ovr=88, age=32)
    team = facility_team(0.75, team_travel="F-", family_treatment="F-", locker_room="D")
    o = dict(offer(star, team_id=30, mult=1.3), team=team, market=MARKET)
    view, inp = active(9, ["MONEY_FIRST"], mode="shadow")
    shadow = run_wave([star], [o], 1, "sh", contract_inputs={1: inp})[0]
    base = run_wave([star], [o], 1, "sh")[0]
    assert (shadow["status"], shadow["utility"]) == (base["status"], base["utility"])
    c = shadow["candidates"][0]
    assert c["policy"]["applied"] is False and "refusals" not in shadow
    # the shadow alternative is exactly what an active policy would have scored, sensitivities included
    act = dict(inp, policy=cp.trial_config(mode="active"))
    sh_score = score(star, team, inp["view"], inp["policy"], inp["context"])
    act_score = score(star, team, act["view"], act["policy"], act["context"])
    assert sh_score["utility"] == pytest.approx(act_score["base_utility"])
    assert sh_score["policy_explanation"]["adjusted_utility"] == act_score["utility"]
    assert act_score["utility"] < act_score["base_utility"]          # the sensitivities lower an active score
    assert "facility_persona" in act_score and act_score["facility_penalty"] == pytest.approx(-0.05)


def test_shadow_trace_records_a_q2_refusal_as_the_shadow_reason():
    """Audit M-1262 F3: a shadow REJECT must say the counterfactual was a Q2 refusal, not a bar miss."""
    star = player(ovr=85, age=26)
    bad = facility_team(0.0, **{k: "F-" for k in rce.CATEGORIES})       # composite 0.0 -> grade F-
    good = facility_team(0.95)
    view, inp = active(9, ())
    shadow_policy = dict(inp["policy"], mode="shadow")
    trace = {}
    o = offer(star, team_id=30, mult=2.0)
    status, _ = acceptance({"offer": o, "team": bad, "market": MARKET}, star, False, persona=view,
                           contract_context=inp["context"], policy=shadow_policy, trace=trace)
    # a shadow policy never turns the offer down itself; the recorded alternative is the refusal
    assert status != "REJECT" or trace.get("refusal") is None
    assert trace["shadow"]["status"] == "REJECT"
    assert trace["shadow"]["refusal"] == "facility_f_high_ego"
    assert trace["shadow"]["facility_sensitivity"]["refusal"] is True
    # a shadow alternative that fails on the bar records no refusal key at all
    plain = {}
    acceptance({"offer": offer(star, team_id=31, mult=0.2), "team": good, "market": MARKET}, star, False,
               persona=view, contract_context=inp["context"], policy=shadow_policy, trace=plain)
    assert "refusal" not in plain["shadow"]


def test_veteran_shift_is_measured_between_the_two_composites_not_the_stored_score():
    """Audit M-1262 F4: a stored score that disagrees with the grades (a partial card, or F1's own 0.006) must not
    move the veteran shift; only the grades do."""
    veteran = player(age=32)
    _view, inp = active(5, ())
    # grades all A+ but a stored composite telling a different story: the personalisation has nothing to add
    team = facility_team(0.20, **{k: "A+" for k in rce.CATEGORIES})
    u = score(veteran, team, inp["view"], inp["policy"], inp["context"])
    assert u["facility_persona"] == pytest.approx(1.0) and u["facility_sensitivity"]["weights_personalised"] is True
    assert u["utility"] == pytest.approx(u["base_utility"])             # no shift from a mismatched stored score
    # a partial grades dict: family/travel equal, so the shift is the difference over the present categories only
    partial = dict(NEUTRAL_TEAM, facility_score=0.75, facility_grades={"team_travel": "F-", "family_treatment": "A+"})
    scores = fae.facility_grade_scores(partial["facility_grades"])
    personal = fae.facility_composite(scores, fae.FACILITY_WEIGHTS_PERSONAL)
    baseline = fae.facility_composite(scores, rce.FACILITY_WEIGHTS)
    assert personal == pytest.approx(0.50) and baseline == pytest.approx(0.40)
    up = score(veteran, partial, inp["view"], inp["policy"], inp["context"])
    assert up["facility_persona"] == pytest.approx(personal)
    assert up["utility"] == pytest.approx(up["base_utility"] + W_DEFAULT["team"] * fae.ORG_FACILITY_W
                                          * (personal - baseline), abs=1e-4)
    # and the wave mode still agrees: no facility key at all for a player without the persona view
    assert "facility_sensitivity" not in score(veteran, partial)


def test_the_grades_alone_supply_what_the_shift_and_the_refusal_read():
    """P5-12's wave wiring hands only the categories (transactions_engine.plan_offers), never the stored composite:
    the sensitivity derives the baseline over the same grades for both the Q2 refusal and the veteran shift, and a
    team dict carrying neither key still sees nothing."""
    high = player(ovr=85, age=25)
    f_team = dict(NEUTRAL_TEAM, facility_grades={k: "F" for k in rce.CATEGORIES})
    _view, inp = active(9, ())
    trace = {}
    status, counter = acceptance({"offer": offer(high, mult=2.0), "team": f_team, "market": MARKET}, high, False,
                                 persona=inp["view"], contract_context=inp["context"], policy=inp["policy"],
                                 trace=trace)
    assert (status, counter) == ("REJECT", None) and trace["refusal"] == "facility_f_high_ego"
    # the same card with no composite: the derived baseline is what the refusal band reads
    f_team_score = score(high, f_team, inp["view"], inp["policy"], inp["context"])
    assert f_team_score["facility_sensitivity"]["refusal"] is True
    assert "facility" not in f_team_score                       # the base modifier stays off without the composite
    # a veteran on a bad travel/family card: the shift is measured from the grades' own baseline
    veteran = player(age=32)
    graded = dict(NEUTRAL_TEAM, facility_grades=dict(GOOD, team_travel="F-", family_treatment="F-"))
    u = score(veteran, graded, inp["view"], inp["policy"], inp["context"])
    assert u["facility_persona"] == pytest.approx(0.50)
    assert u["utility"] == pytest.approx(u["base_utility"] + W_DEFAULT["team"] * fae.ORG_FACILITY_W * (0.50 - 0.75),
                                         abs=1e-6)
    # no grades at all: exactly the pre-P5 arithmetic
    assert "facility_sensitivity" not in score(veteran, NEUTRAL_TEAM, inp["view"], inp["policy"], inp["context"])


def test_counter_candidates_cap_minimum_only_groups_at_1_to_2_years():
    """NIT-N2 (M-3448): LS counters stay capped at 1 year (age >= 35) or 2 years (age < 35) like offer_years."""
    from engines.free_agency_engine import _counter_candidates
    offer = {"team_id": 1, "player_id": 99, "years": 1, "total_value": 1_200_000, "bonus": 0, "guaranteed": 0}
    ls_31 = {"id": 99, "group": "LS", "age": 31, "ovr": 75}
    ls_36 = {"id": 99, "group": "LS", "age": 36, "ovr": 75}
    wr_31 = {"id": 99, "group": "WR", "age": 31, "ovr": 75}
    assert {c["years"] for _, c in _counter_candidates(offer, ls_31)} == {2}
    assert {c["years"] for _, c in _counter_candidates(offer, ls_36)} == {1}
    assert {c["years"] for _, c in _counter_candidates(offer, wr_31)} == {4}
