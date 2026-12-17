"""The report-card score scale, end to end on real Postgres (audit M-1262 F1).

`team_report_cards.overall_score` is `NUMERIC(4,3)` and holds the composite on a **0-1** scale: the producers write
`engines.report_card_engine.facility_score(card)` (`engines/report_card_run.py:226`) or `round(..., 3)`
(`server/front_office_api.py:575`). Both free-agency readers used to divide it by 100
(`engines/transactions_engine.py:facility_scores`, `server/franchise_api.py:team_context`), so every graded team
read back as 0.0018-0.01, `score_to_grade` said `F-` for all 32, and P5-12's Q2 refusal turned down every graded
team for every high-ego player (audit M-1262 F1, HIGH).

The unit suites feed `facility_score` by hand, so nothing there could see the scale. This suite writes cards the way
the producer does, reads them back through both readers, and asserts the read score and its grade equal what was
stored. It runs on a scratch database only and leaves the rows it made behind only long enough for its own checks.

Run:
    MADDEN_TEST_DB_NAME=mu_scratch_builder_partials_facility_test pytest -m integration tests/test_facility_score_scale.py
"""
import os

import psycopg2
import pytest

from engines import free_agency_engine as fae
from engines import report_card_engine as rce
from engines import transactions_engine as te
from server import franchise_api as fa

pytestmark = pytest.mark.integration

DB_NAME = os.environ.get("MADDEN_TEST_DB_NAME", "madden_test")
DSN = os.environ.get("TEST_DATABASE_URL", f"host=localhost dbname={DB_NAME} user=postgres password=postgres")
SEASON = 2026
# team ids far above the seeded league's, so a scratch copy that also carries the 32 real teams is untouched
A_PLUS_TEAM, MID_TEAM, FAILING_TEAM = 9001, 9002, 9003
TEAMS = {A_PLUS_TEAM: "ZAA", MID_TEAM: "ZBB", FAILING_TEAM: "ZCC"}


def card_of(grade, **overrides):
    """A report card with every category at `grade` (report_card_engine's eight categories)."""
    card = {k: grade for k in rce.CATEGORIES}
    card.update(overrides)
    return card


def stored(card):
    """(overall_score, overall_grade) exactly as `engines/report_card_run.py:226-227` writes them."""
    score = rce.facility_score(card)
    return score, rce.score_to_grade(score)


def write_card_at(cur, team_id, season, card):
    score, grade = stored(card)
    updates = ", ".join(f"{k} = EXCLUDED.{k}" for k in rce.CATEGORIES)
    cur.execute("INSERT INTO team_report_cards (season, team_id, " + ", ".join(rce.CATEGORIES) +
                ", overall_score, overall_grade) VALUES (%s, %s, " + ", ".join(["%s"] * 8) + ", %s, %s) "
                "ON CONFLICT (season, team_id) DO UPDATE SET " + updates +
                ", overall_score = EXCLUDED.overall_score, overall_grade = EXCLUDED.overall_grade",
                (season, team_id, *[card[k] for k in rce.CATEGORIES], score, grade))
    return score, grade


def write_card(cur, team_id, card):
    return write_card_at(cur, team_id, SEASON, card)


@pytest.fixture()
def cur():
    conn = psycopg2.connect(DSN)
    conn.autocommit = True
    c = conn.cursor()
    try:
        for team_id, abbr in TEAMS.items():
            c.execute("INSERT INTO teams (id, name, abbreviation) VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
                      (team_id, f"Scale Test {abbr}", abbr))
            c.execute("INSERT INTO team_seasons (season, team_id, wins, losses, popularity_index) "
                      "VALUES (%s, %s, 8, 9, 50) ON CONFLICT DO NOTHING", (SEASON, team_id))
        yield c
    finally:
        c.execute("DELETE FROM gm_team_seasons WHERE team_id = ANY(%s)", (list(TEAMS),))
        c.execute("DELETE FROM team_report_cards WHERE team_id = ANY(%s)", (list(TEAMS),))
        c.execute("DELETE FROM team_seasons WHERE team_id = ANY(%s)", (list(TEAMS),))
        c.execute("DELETE FROM teams WHERE id = ANY(%s)", (list(TEAMS),))
        conn.close()


def read_both(cur, team_id):
    """(score, grade) as the free-agency readers see it: the wave reader and the /api/franchise one."""
    from_wave = te.fetch_teams(cur, SEASON)[team_id]["facility_score"]
    from_api = fa.team_context(cur, team_id, SEASON)["facility_score"]
    assert from_wave == pytest.approx(from_api), "the two readers disagree about the same row"
    return from_wave, rce.score_to_grade(from_wave)


def test_the_column_is_a_0_to_1_scale(cur):
    """NUMERIC(4,3) cannot hold a 0-100 score, which is what the readers' /100 assumed it held."""
    with pytest.raises(psycopg2.errors.NumericValueOutOfRange):
        cur.execute("INSERT INTO team_report_cards (season, team_id, " + ", ".join(rce.CATEGORIES) +
                    ", overall_score, overall_grade) VALUES (%s, %s, " + ", ".join(["%s"] * 8) + ", %s, %s)",
                    (SEASON, A_PLUS_TEAM, *["A+"] * 8, 100.0, "A+"))


def test_an_a_plus_card_reads_back_as_one_and_a_plus(cur):
    score, grade = write_card(cur, A_PLUS_TEAM, card_of("A+"))
    assert (score, grade) == (1.0, "A+")
    read_score, read_grade = read_both(cur, A_PLUS_TEAM)
    assert read_score == pytest.approx(score)
    assert read_grade == grade == "A+"


def test_a_mid_card_reads_back_at_its_stored_grade(cur):
    card = card_of("C")
    score, grade = write_card(cur, MID_TEAM, card)
    assert (score, grade) == (pytest.approx(0.58), "C")
    read_score, read_grade = read_both(cur, MID_TEAM)
    assert read_score == pytest.approx(score)
    assert read_grade == grade


def test_the_q2_refusal_fires_on_a_real_f_card_and_not_on_a_good_one(cur):
    """F1's real damage: through the /100 read, the Q2 refusal turned down every graded team (the A+ club too)."""
    write_card(cur, A_PLUS_TEAM, card_of("A+"))
    write_card(cur, MID_TEAM, card_of("C"))
    write_card(cur, FAILING_TEAM, card_of("F-"))
    teams = te.fetch_teams(cur, SEASON)
    view = {"status": "stored", "origin": "generated", "sliders": {"confidence": 9}, "traits": [],
            "revision": 0, "persona_id": "p-1", "catalogue_version": "c", "core_version": "v",
            "view_version": "views-v2"}
    player = {"id": 1, "group": "WR", "ovr": 88, "age": 26}
    active = {"mode": "active"}
    good = fae.facility_sensitivity(view, player, teams[A_PLUS_TEAM], active)
    mid = fae.facility_sensitivity(view, player, teams[MID_TEAM], active)
    failing = fae.facility_sensitivity(view, player, teams[FAILING_TEAM], active)
    assert good is None and mid is None, "a high-ego player must not refuse an A+ or a C club"
    assert failing["refusal"] is True and "high_ego_facility_refusal" in failing["reasons"]
    # and the refusal really reaches acceptance: the A+ club keeps a 2x offer, the F- club loses it
    from engines import personality_contract_policy as cp
    from engines.free_agency_engine import acceptance
    context = cp.neutral_context("mu:scale-test", 1, {"season": SEASON, "week": 25, "stage": "FREE_AGENCY"}, "b1",
                                 persona_id="p-1", revision=0, team_ids=(A_PLUS_TEAM, MID_TEAM, FAILING_TEAM))
    context["career"]["established"], context["security"]["secure"] = True, True
    context["security"]["through_season"] = SEASON - 1
    policy = cp.trial_config(mode="active")
    best = {"offer": {"team_id": A_PLUS_TEAM, "player_id": 1, "years": 2, "total_value": 60_000_000},
            "market": None}
    status, _ = acceptance(dict(best, team=teams[A_PLUS_TEAM]), player, False, persona=view,
                           contract_context=context, policy=policy)
    assert status != "REJECT"
    refused, counter = acceptance(dict(best, team=teams[FAILING_TEAM]), player, False, persona=view,
                                 contract_context=context, policy=policy)
    assert (refused, counter) == ("REJECT", None)


# ------------------------------------------------------ T-40 (M-5391): PG-gated parity ------
def test_team_context_equals_fetch_teams_on_postgres(cur):
    """M-5391 F2: the /api/franchise reader and transactions_engine.fetch_teams read the same latest card
    <= season (an S+1 card is ignored), the same win/loss/popularity/direction and the same facility inputs."""
    write_card_at(cur, A_PLUS_TEAM, SEASON - 2, card_of("A+"))
    write_card_at(cur, A_PLUS_TEAM, SEASON + 1, card_of("F-"))
    cur.execute("INSERT INTO gm_team_seasons (team_id, season, direction) VALUES (%s, %s, %s) "
                "ON CONFLICT (team_id, season) DO UPDATE SET direction = EXCLUDED.direction",
                (A_PLUS_TEAM, SEASON, "CONTEND"))
    cur.execute("UPDATE team_seasons SET wins = 10, losses = 7, popularity_index = 60 WHERE team_id = %s AND season = %s",
                (A_PLUS_TEAM, SEASON))
    teams = te.fetch_teams(cur, SEASON)
    for team_id in TEAMS:
        api = fa.team_context(cur, team_id, SEASON)
        eng = teams[team_id]
        assert api["wins"] == eng["wins"] and api["losses"] == eng["losses"]
        assert api["popularity_index"] == eng["popularity_index"]
        assert api["direction"] == eng["direction"]
        assert api["facility_score"] == eng["facility_score"]
        assert api["facility_grades"] == eng["facility_grades"]
    assert fa.team_context(cur, A_PLUS_TEAM, SEASON)["facility_score"] == pytest.approx(1.0)
    assert fa.team_context(cur, A_PLUS_TEAM, SEASON)["facility_grades"]["team_travel"] == "A+"


def _fa_wave_team_from_plan_offers(team_rows, grades, player, market):
    """CAR-like team dict produced by transactions_engine.plan_offers (the engine's own FA builder)."""
    from engines import trade_value as tv
    from engines.gm_direction import SLOTS
    positions = {"QB": "QB", "RB": "HB", "WR": "WR", "TE": "TE", "OT": "LT", "IOL": "C", "EDGE": "LEDG",
                 "DT": "DT", "LB": "MIKE", "CB": "CB", "S": "FS", "K": "K", "P": "P", "LS": "LS"}
    team_id, other_id = A_PLUS_TEAM, MID_TEAM
    players, pid = {}, 1000
    for t in (team_id, other_id):
        for group, n in SLOTS.items():
            for k in range(n + 1):
                players[pid] = {"id": pid, "team_id": t, "pos": positions[group], "group": group,
                                "ovr": 75 if k < n else 65, "age": 26, "dev": "Normal", "yoe": 4,
                                "status": "ROSTER", "contract": None, "contract_start": None}
                pid += 1
    players[50] = {"id": 50, "team_id": None, "pos": player["position"], "group": "CB",
                   "ovr": player["overall"], "age": player["age"], "dev": player["dev_trait"], "yoe": player["yoe"],
                   "status": "FA", "contract": None, "contract_start": None}
    teams = {}
    for tid in (team_id, other_id):
        row = team_rows[tid]
        teams[tid] = {"team_id": tid, "abbr": row["abbr"], "wins": row["wins"], "losses": row["losses"],
                      "direction": row["direction"], "popularity_index": row["popularity_index"],
                      "facility_grades": grades if tid == team_id else row["facility_grades"]}
    fits = tv.build_fits([], [], [])
    if market is not None:
        fits["market"] = market
    league = {"season": SEASON, "target": SEASON + 1, "teams": teams,
              "cap": {team_id: 255_000_000, other_id: 255_000_000}, "players": players, "fits": fits}
    for i in range(200):
        offers = te.plan_offers(league, "FREE_AGENCY", 3, f"t40-pg-{i}")
        hit = next((o for o in offers if o["team_id"] == team_id and o["player_id"] == 50), None)
        if hit is not None:
            assert "facility_score" not in hit["team"]
            assert hit["team"]["facility_grades"] == grades
            return hit["team"]
    raise AssertionError("plan_offers produced no offer for the T-40 PG parity team")


def _t40_policy_inputs(team_id):
    from engines import personality_contract_policy as cp
    view = {"status": "stored", "origin": "generated", "sliders": {}, "traits": [], "revision": 0,
            "persona_id": "p-50", "catalogue_version": "c", "core_version": "v", "view_version": "views-v2"}
    context = cp.neutral_context("mu:t40-pg", 50, {"season": SEASON, "week": 30, "stage": "FREE_AGENCY"}, "b1",
                                 persona_id="p-50", revision=0, team_ids=(team_id,))
    context["career"]["established"], context["security"]["secure"] = True, True
    context["security"]["through_season"] = SEASON - 1
    return {"view": view, "context": context, "policy": cp.trial_config(mode="active")}


def test_fa_user_scorer_matches_engine_wave_on_postgres(cur):
    """M-5391 F1 repro on real PG: CAR 10-7 CONTEND, CB age 27 OVR 78, offseason week 30, active neutral policy.
    All-A+ $3.0M/2y and all-D- $3.5M score and decide identically to the engine's plan_offers team dict."""
    from engines import free_agency_engine as fae_pg
    cur.execute("UPDATE team_seasons SET wins = 10, losses = 7, popularity_index = 60 "
                "WHERE team_id = %s AND season = %s", (A_PLUS_TEAM, SEASON))
    cur.execute("INSERT INTO gm_team_seasons (team_id, season, direction) VALUES (%s, %s, %s) "
                "ON CONFLICT (team_id, season) DO UPDATE SET direction = EXCLUDED.direction",
                (A_PLUS_TEAM, SEASON, "CONTEND"))
    player = {"player_id": 50, "name": "Young Corner", "position": "CB", "age": 27, "overall": 78, "yoe": 5,
              "archetype": None, "dev_trait": "Normal", "is_free_agent": True}
    T = fa.league_year(SEASON, 30)
    ctx = {"season": SEASON, "week": 30, "T": T, "team": {"id": A_PLUS_TEAM, "abbr": "ZAA"}}
    inputs = _t40_policy_inputs(A_PLUS_TEAM)
    market = fa.market_fit(cur, SEASON)
    cases = ((card_of("A+"), {"years": 2, "total_value": 3_000_000, "bonus": 375_000, "guaranteed": 1_000_000},
              "REJECT"),
             (card_of("D-"), {"years": 2, "total_value": 3_500_000, "bonus": 437_500, "guaranteed": 1_166_667},
              "COUNTER"))
    for card, terms, expected in cases:
        write_card(cur, A_PLUS_TEAM, card)
        extra = {}
        score, decision, counter, depth, _bar = fa._score(
            cur, ctx, player, terms["years"], terms["total_value"], terms["bonus"], terms["guaranteed"],
            [], inputs, extra, kind="FREE_AGENT")
        assert extra["team"]["facility_grades"] == card
        assert "facility_score" not in extra["team"]
        assert "scheme_fit" not in extra["team"]
        team_rows = te.fetch_teams(cur, SEASON)
        eng_team = _fa_wave_team_from_plan_offers(team_rows, card, player, market)
        eng_player = fa.fa_player(player, SEASON, T)
        offer = {"team_id": A_PLUS_TEAM, "player_id": 50, "years": terms["years"],
                 "total_value": terms["total_value"], "bonus": terms["bonus"],
                 "guaranteed": terms["guaranteed"], "projected_depth": depth}
        kw = {"contract_context": inputs["context"], "policy": inputs["policy"]}
        eng_score = fae_pg.offer_utility(offer, eng_player, eng_team, market, inputs["view"], **kw)
        trace = {}
        eng_decision, eng_counter = fae_pg.acceptance(
            {"offer": offer, "team": eng_team, "market": market, "score": eng_score}, eng_player,
            fa.in_season(30), persona=inputs["view"], trace=trace, **kw)
        assert score["utility"] == eng_score["utility"], (card, score["utility"], eng_score["utility"])
        assert (decision, counter) == (eng_decision, eng_counter), (card, decision, eng_decision)
        assert decision == expected, (card, decision, score["utility"])
        assert eng_team["projected_depth"][50] == depth
