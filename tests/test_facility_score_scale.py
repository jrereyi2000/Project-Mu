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


def write_card(cur, team_id, card):
    score, grade = stored(card)
    cur.execute("INSERT INTO team_report_cards (season, team_id, " + ", ".join(rce.CATEGORIES) +
                ", overall_score, overall_grade) VALUES (%s, %s, " + ", ".join(["%s"] * 8) + ", %s, %s) "
                "ON CONFLICT (season, team_id) DO UPDATE SET overall_score = EXCLUDED.overall_score, "
                "overall_grade = EXCLUDED.overall_grade",
                (SEASON, team_id, *[card[k] for k in rce.CATEGORIES], score, grade))
    return score, grade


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
