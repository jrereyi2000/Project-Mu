"""Unit tests for the coaching carousel: the coach hot seat (engines/coach_hot_seat.py: Black Monday and playoff
exits), coordinator firings and hiring picks (engines/coaching_carousel.py), and the offseason-manifest warnings
(newsroom/offseason_service.hot_seat_warnings). Pure: no database.

Run: python3 -m unittest tests.test_coach_hot_seat
"""
import random
import unittest
from unittest import mock

from engines.coach_hot_seat import (MIDSEASON_MAX_FIRES, REGULAR_WEEKS, MAX_EXIT_FIRES, MAX_FIRES, MIN_FIRES,
                                    contender_seat, hot_seat, midseason_ready, midseason_seat)
from engines.coaching_carousel import (APPEAL_WEIGHTS, FIRST_SEASON, coordinator_candidacy, coordinator_seat,
                                      opening_appeal, owns, percentiles, pick)
from newsroom.offseason_service import hot_seat_warnings

SEASON = 2036


def coach(team_id, wins, expected, **kw):
    r = {"team_id": team_id, "abbr": f"T{team_id}", "coach_id": 100 + team_id, "coach_name": f"Coach {team_id}",
         "start_season": 2030, "wins": wins, "losses": 17 - wins, "expected_wins": expected, "wins_before": 9,
         "losses_before": 8, "made_playoffs": False, "playoffs_before": False, "super_bowl_win": None,
         "user_controlled": False, "coach_gm": False}
    r.update(kw)
    return r


class ScoreTests(unittest.TestCase):
    def test_terms(self):
        hist = [{"season": SEASON - 2, "wins": 6, "losses": 11, "playoffs": False, "result": "MISSED"},
                {"season": SEASON - 1, "wins": 5, "losses": 12, "playoffs": False, "result": "MISSED"}]
        h = hot_seat([coach(1, 4, 8.0, history=hist)], SEASON, min_fires=0)[1]
        t = h["inputs"]["terms"]
        self.assertEqual((t["record"], t["shortfall"], t["losing_run"], t["drought"]), (0.9, 1.0, 0.6, 0.1))
        self.assertEqual(h["score"], 2.6)
        self.assertEqual(h["inputs"]["p"], 0.95)                    # capped at 0.95

    def test_protections(self):
        base = hot_seat([coach(1, 6, 9.0)], SEASON)[1]["score"]
        self.assertEqual(hot_seat([coach(1, 6, 9.0, playoffs_before=True)], SEASON)[1]["score"], round(base - 0.4, 3))
        self.assertEqual(hot_seat([coach(1, 6, 9.0, super_bowl_win=SEASON - 2)], SEASON)[1]["score"], base - 1.0)
        self.assertEqual(hot_seat([coach(1, 6, 9.0, super_bowl_win=SEASON - 3)], SEASON)[1]["score"], base)
        self.assertEqual(hot_seat([coach(1, 6, 9.0, start_season=SEASON - 1)], SEASON)[1]["inputs"]["terms"]
                         ["second_season"], -0.3)
        deep = [{"season": SEASON - 2, "wins": 12, "losses": 5, "playoffs": True, "result": "CONFERENCE"}]
        self.assertEqual(hot_seat([coach(1, 6, 9.0, history=deep)], SEASON)[1]["inputs"]["terms"]["deep_run"], -0.3)

    def test_losing_run_needs_him_there_last_season(self):
        rows = [coach(1, 6, 7.0, start_season=SEASON, wins_before=3, losses_before=14)]
        self.assertEqual(hot_seat(rows, SEASON)[1]["inputs"]["terms"]["losing_run"], 0.0)
        rows = [coach(1, 6, 7.0, wins_before=3, losses_before=14)]
        self.assertEqual(hot_seat(rows, SEASON)[1]["inputs"]["terms"]["losing_run"], 0.3)

    def test_drought_counts_seasons_since_his_last_playoff_trip(self):
        hist = [{"season": s, "wins": 8, "losses": 9, "playoffs": s == 2031, "result": None} for s in range(2030, SEASON)]
        h = hot_seat([coach(1, 7, 7.0, history=hist)], SEASON)[1]["inputs"]
        self.assertEqual(h["seasons_without_playoffs"], 5)          # 2032-2036
        self.assertEqual(h["terms"]["drought"], 0.3)

    def test_no_expected_wins_counts_no_shortfall(self):
        self.assertEqual(hot_seat([coach(1, 3, None)], SEASON)[1]["inputs"]["terms"]["shortfall"], 0.0)


class FiringTests(unittest.TestCase):
    def test_who_is_safe(self):
        cases = {"made the playoffs": {"made_playoffs": True}, "first season": {"start_season": SEASON},
                 "JR's team": {"user_controlled": True}}
        for why, kw in cases.items():
            h = hot_seat([coach(1, 2, 10.0, **kw)], SEASON)[1]
            self.assertFalse(h["fire"])
            self.assertEqual(h["inputs"]["safe"], why)
        h = hot_seat([coach(1, 9, 9.0)], SEASON)[1]
        self.assertEqual(h["inputs"]["safe"], "below the line")
        # JR, 2026-11-10: a coach-GM is firable like any head coach; the GM seat vacates with him.
        gm_h = hot_seat([coach(1, 0, 6.0, wins_before=0, losses_before=17, coach_gm=True)], SEASON)[1]
        self.assertIsNone(gm_h["inputs"]["safe"])
        self.assertFalse(h["fire"])                                 # under FLOOR_LINE: never fired to fill the floor

    def test_floor_fills_with_the_next_worst(self):
        rows = [coach(t, 5 + t % 2, 5.0 + t % 2) for t in range(1, 10)]   # 0.7 or 0.5: below the line
        out = hot_seat(rows, SEASON)
        fired = sorted(t for t in out if out[t]["fire"])
        self.assertEqual(len(fired), MIN_FIRES)
        self.assertTrue(all(out[t]["inputs"]["floor"] for t in fired))
        worst = sorted(out, key=lambda t: (-out[t]["score"], t))[:MIN_FIRES]
        self.assertEqual(fired, sorted(worst))
        self.assertFalse(any(v["fire"] for v in hot_seat(rows, SEASON, min_fires=0).values()))

    def test_seeded_and_capped_worst_first(self):
        ids, i = [], 0
        while len(ids) < MAX_FIRES + 2:
            if random.Random(f"coachseat:{SEASON}:T{i}").random() < 0.95:
                ids.append(i)
            i += 1
        rows = [coach(t, 0, 1.2 + n * 0.15, wins_before=3, losses_before=14)   # all score high, p = 0.95
                for n, t in enumerate(ids)]
        out = hot_seat(rows, SEASON)
        self.assertEqual(out, hot_seat(rows, SEASON))                     # deterministic
        fired = [t for t in ids if out[t]["fire"]]
        self.assertEqual(fired, ids[2:])                                  # the MAX_FIRES worst scores
        self.assertTrue(all(out[t]["inputs"].get("capped") for t in ids[:2]))


class ContenderTests(unittest.TestCase):
    def row(self, **kw):
        r = coach(1, 12, 10.5, start_season=2030, made_playoffs=True, playoff_wins=0, champion=False, flops_before=1)
        r.update(kw)
        return r

    def test_one_and_done_contender_again(self):
        h = contender_seat([self.row()], SEASON)[1]
        self.assertEqual(h["inputs"]["terms"], {"no_playoff_win": 0.5, "contender": 0.5, "flops_before": 0.5,
                                                "shortfall": 0.0, "super_bowl": 0.0})
        self.assertEqual(h["inputs"]["p"], 0.35)

    def test_a_playoff_win_or_a_title_protects(self):
        self.assertEqual(contender_seat([self.row(playoff_wins=1)], SEASON)[1]["score"], 1.0)
        self.assertEqual(contender_seat([self.row(champion=True)], SEASON)[1]["inputs"]["safe"], "won the Super Bowl")
        self.assertEqual(contender_seat([self.row(super_bowl_win=SEASON - 1)], SEASON)[1]["score"], 0.5)

    def test_not_a_contender_and_short_tenure(self):
        self.assertEqual(contender_seat([self.row(wins=10, expected_wins=9.0, flops_before=0)], SEASON)[1]["score"], 0.5)
        self.assertEqual(contender_seat([self.row(start_season=SEASON - 1)], SEASON)[1]["inputs"]["safe"],
                         "tenure under 3 seasons")

    def test_cap_counts_earlier_exits(self):
        rows = [self.row(team_id=t, abbr=f"T{t}", flops_before=2) for t in range(40)]
        out = contender_seat(rows, SEASON, max_fires=0)
        self.assertFalse(any(v["fire"] for v in out.values()))
        self.assertLessEqual(sum(v["fire"] for v in contender_seat(rows, SEASON).values()), MAX_EXIT_FIRES)


class CoordinatorTests(unittest.TestCase):
    def row(self, **kw):
        r = {"team_id": 1, "abbr": "T1", "role": "DC", "coordinator_id": 9, "name": "DC Nine", "start_season": 2030,
             "unit_rank": 28, "talent_rank": 10, "unit_rank_before": 24, "hc_slant": "OFFENSIVE", "hc_score": 1.2,
             "playoff_wins": 0, "user_controlled": False}
        r.update(kw)
        return r

    def test_terms(self):
        t = coordinator_seat([self.row()], SEASON)[(1, "DC")]["inputs"]["terms"]
        self.assertEqual(t, {"gap": 1.8, "bottom_unit": 0.5, "bottom_again": 0.25, "scapegoat": 0.5,
                             "playoff_win": 0.0})

    def test_head_coach_on_that_side_takes_half_the_blame(self):
        t = coordinator_seat([self.row(hc_slant="DEFENSIVE")], SEASON)[(1, "DC")]["inputs"]["terms"]
        self.assertEqual(t["gap"], 0.9)

    def test_first_year_line_and_jr(self):
        r = self.row(start_season=SEASON, unit_rank=20, talent_rank=8, hc_score=0)     # 1.2 < 1.5 in year one
        self.assertEqual(coordinator_seat([r], SEASON)[(1, "DC")]["inputs"]["safe"], "below the line")
        r = self.row(user_controlled=True)
        self.assertEqual(coordinator_seat([r], SEASON)[(1, "DC")]["inputs"]["safe"], "JR's team")


class HiringTests(unittest.TestCase):
    def test_pick_is_seeded(self):
        cands = [{"key": "a", "score": 1.0}, {"key": "b", "score": 0.9}, {"key": "c", "score": -2.0}]
        self.assertEqual(pick(cands, "x")["key"], pick(cands, "x")["key"])
        picks = [pick(cands, f"k{i}")["key"] for i in range(400)]
        self.assertEqual(set(picks) & {"a", "b"}, {"a", "b"})             # noise: the close call goes both ways
        self.assertLess(picks.count("c"), 20)                             # a long shot almost never wins

    def test_candidacy(self):
        good = coordinator_candidacy(3, 15, playoff_wins=2, champion=True, years=5)
        bad = coordinator_candidacy(30, 5, years=1)
        self.assertGreater(good, 1.5)
        self.assertLess(bad, -1.5)
        self.assertEqual(coordinator_candidacy(None, None), 0.0)


class OpeningAppealTests(unittest.TestCase):
    def test_weights_and_missing_parts(self):
        self.assertAlmostEqual(sum(APPEAL_WEIGHTS.values()), 1.0)
        self.assertEqual(opening_appeal({}), 0.5)                         # nothing known: middling
        best = {k: 1.0 for k in APPEAL_WEIGHTS}
        self.assertEqual(opening_appeal(best), 1.0)

    def test_quarterback_matters_most_and_churn_hurts(self):
        qb_job = opening_appeal({"qb": 1.0, "cap": 0.0})
        cap_job = opening_appeal({"qb": 0.0, "cap": 1.0})
        self.assertGreater(qb_job, cap_job)
        self.assertAlmostEqual(opening_appeal({"churn": 2}), 0.4)

    def test_percentiles(self):
        self.assertEqual(percentiles({"a": 1, "b": 2, "c": 3, "d": None}), {"a": 0.0, "b": 0.5, "c": 1.0, "d": 0.5})
        self.assertEqual(percentiles({"a": 0, "b": 0}), {"a": 0.5, "b": 0.5})


class ManifestReconcileTests(unittest.TestCase):
    def test_before_the_hiring_cycle(self):
        firings = [{"team": "KC", "coach": "Ron Leonard"}]
        moves = [{"team": "CAR", "incoming_coach": "X"}, {"team": "DEN", "incoming_coach": "Y"}]
        w = hot_seat_warnings(firings, moves, hired=False, jr_teams={"CAR", "IND"})
        self.assertEqual(len(w), 2)
        self.assertTrue(w[0].startswith("KC: the hot seat fired Ron Leonard; Mu names his replacement"))
        self.assertTrue(w[1].startswith("DEN: Mu runs the coaching carousel for CPU teams"))

    def test_after_the_hiring_cycle(self):
        w = hot_seat_warnings([{"team": "KC", "coach": "Ron Leonard"}], [{"team": "IND"}], True, {"CAR", "IND"})
        self.assertEqual(w, [])


class OwnsCursor:
    """league_state's current season and whether the carousel left rows (hot seat, coordinator review, staff moves)
    for the season asked about."""
    def __init__(self, current, touched):
        self.current, self.touched, self._row = current, touched, None

    def execute(self, sql, args=None):
        self._row = (self.current,) if "league_state" in sql else (args["s"] in self.touched,)

    def fetchone(self):
        return self._row


class OwnsTest(unittest.TestCase):
    """coaching_carousel.owns: every season from 2026 (a fresh franchise's first) on, except one the league finished
    before the carousel ever ran for it (madden_2036's manifest-staffed 2035)."""

    def test_first_season_is_a_fresh_franchises_first(self):
        self.assertEqual(FIRST_SEASON, 2026)
        self.assertFalse(owns(OwnsCursor(2026, set()), 2025))

    def test_current_season_always_owned(self):
        self.assertTrue(owns(OwnsCursor(2026, set()), 2026))
        self.assertTrue(owns(OwnsCursor(2036, set()), 2036))

    def test_past_season_owned_only_if_the_carousel_ran_for_it(self):
        self.assertFalse(owns(OwnsCursor(2036, set()), 2035))          # madden_2036: the manifest staffed 2035
        self.assertTrue(owns(OwnsCursor(2027, {2026}), 2026))          # a PC franchise just rolled over


if __name__ == "__main__":
    unittest.main()


class GmSeatVacateTests(unittest.TestCase):
    """D4 (§2.3): a coach who also holds the GM seat takes the seat with him when he is fired."""

    def test_firing_a_coach_gm_vacates_the_gm_seat_and_settles_the_contract(self):
        from engines import coach_hot_seat as chs

        class Cur:
            def __init__(self):
                self.sql, self._row = [], None

            def execute(self, q, a=None):
                s = " ".join(str(q).split())
                self.sql.append(s)
                if "to_regclass('gm_profiles')" in s:
                    self._row = (True,)
                elif s.startswith("SELECT id FROM gm_profiles"):
                    self._row = (77,)
                else:
                    self._row = None

            def fetchone(self):
                return self._row

            def fetchall(self):
                return []

        cur = Cur()
        rep = {"fired": [], "decided": []}
        row = {"team_id": 5, "abbr": "T5", "coach_id": 41, "coach_name": "Coach 5"}
        chs._store(cur, SEASON, "BLACK_MONDAY", [row],
                   {5: {"coach_id": 41, "score": 2.5, "fire": True, "inputs": {}}}, rep, lambda *a: None)
        self.assertIn("UPDATE gm_profiles SET end_season = %s, end_reason = %s WHERE id = %s", cur.sql)
        self.assertEqual(rep["gm_seats_vacated"], [5])

    def test_a_fired_coach_without_the_gm_seat_leaves_gm_profiles_alone(self):
        from engines import coach_hot_seat as chs

        class Cur:
            def __init__(self):
                self.sql, self._row = [], None

            def execute(self, q, a=None):
                s = " ".join(str(q).split())
                self.sql.append(s)
                self._row = (True,) if "to_regclass('gm_profiles')" in s else None

            def fetchone(self):
                return self._row

            def fetchall(self):
                return []

        cur = Cur()
        rep = {"fired": [], "decided": []}
        row = {"team_id": 5, "abbr": "T5", "coach_id": 41, "coach_name": "Coach 5"}
        chs._store(cur, SEASON, "BLACK_MONDAY", [row],
                   {5: {"coach_id": 41, "score": 2.5, "fire": True, "inputs": {}}}, rep, lambda *a: None)
        self.assertFalse(any(s.startswith("UPDATE gm_profiles") for s in cur.sql))
        self.assertNotIn("gm_seats_vacated", rep)


class SettleFullControlTests(unittest.TestCase):
    """M-0119 N5: the fired coach's Full Control deal is fired on the spot, with its buyout."""

    def test_the_hc_row_is_fired_with_a_buyout(self):
        from engines import coach_hot_seat as chs

        class Cur:
            def __init__(self):
                self.sql = []

            def execute(self, q, a=None):
                s = " ".join(str(q).split())
                self.sql.append((s, a))

            def fetchone(self):
                if "to_regclass" in self.sql[-1][0]:
                    return (True,)
                return (5, 10_000_000, 3, 0, 5, 2033)          # stored remaining is stale: last rolled for 2035

        cur = Cur()
        chs._settle_full_control(cur, 41, SEASON)
        updates = [a for s, a in cur.sql if s.startswith("UPDATE staff_contracts")]
        self.assertEqual(len(updates), 1)
        remaining, buyout, total, fired, years, row_id = updates[0]
        self.assertEqual((remaining, row_id), (0, 5))
        # M-0150 M1: a 5-year deal signed 2033 covers 2033-2037. Fired at Black Monday 2036, the season the settle
        # zeroed is in no payroll, so the buyout carries 2036-2037: two seasons. Not the stored three.
        self.assertEqual(buyout, 20_000_000)
        self.assertEqual((total, fired, years), (buyout, SEASON, 2))


class MidseasonTests(unittest.TestCase):
    """JR's rule (2026-11-17): a head coach may be fired mid-season only for severe underperformance, and only if he
    is not newly hired. `midseason_seat` is pure, in hot_seat's shape, and files phase MIDSEASON. A team's games
    played are its wins, losses and ties (Madden's regular-season record), so the evidence bar is the point of each
    record below: the brief's 0-6 case is only six games and is proven not-fired on the bar, and the tenure boundary
    is proven at 0-8, the first winless record that clears MIDSEASON_MIN_GAMES."""

    def row(self, team_id=1, wins=0, losses=8, **kw):
        r = coach(team_id, wins, 8.0)
        r.update({"start_season": SEASON - 2, "losses": losses})   # coach() sets losses = 17 - wins
        r.update(kw)
        return r

    def test_a_severe_start_in_his_first_season_never_fires(self):
        h = midseason_seat([self.row(start_season=SEASON)], SEASON)[1]
        self.assertFalse(h["fire"])
        self.assertEqual(h["inputs"]["safe"], "tenure under 2 seasons")
        self.assertEqual(h["inputs"]["wins"], 0)

    def test_a_severe_start_in_his_third_season_fires(self):
        h = midseason_seat([self.row()], SEASON)[1]
        self.assertEqual(h["inputs"]["tenure"], 3)
        self.assertTrue(h["fire"])
        self.assertIsNone(h["inputs"]["safe"])
        self.assertEqual((h["inputs"]["games"], h["inputs"]["severe"]), (8, True))
        # 0-6 is six games: the evidence bar, checked before the tenure rule, holds him for now.
        early = midseason_seat([self.row(wins=0, losses=6)], SEASON)[1]
        self.assertFalse(early["fire"])
        self.assertEqual(early["inputs"]["safe"], "6 games played")

    def test_the_severe_record_and_the_severe_score(self):
        h = midseason_seat([self.row(wins=2, losses=6)], SEASON)[1]
        self.assertTrue(h["fire"])                                   # 2-6 at the evidence bar: score 2.3
        self.assertEqual(h["score"], 2.3)
        # The severe bar is the Black Monday line + MIDSEASON_SEVERE_MARGIN, so a 2-6 team with a low expected
        # record is held.
        low = midseason_seat([self.row(wins=2, losses=6, expected_wins=1.0)], SEASON)[1]
        self.assertFalse(low["fire"])
        self.assertEqual(low["inputs"]["safe"], "below the severe line")
        # 4-6 is not severe, and 2-5 has only seven games.
        self.assertEqual(midseason_seat([self.row(wins=4, losses=6)], SEASON)[1]["inputs"]["safe"],
                         "4-6, not severe")
        self.assertEqual(midseason_seat([self.row(wins=2, losses=5)], SEASON)[1]["inputs"]["safe"],
                         "7 games played")

    def test_ties_count_as_games_played(self):
        """M-4222 NIT: `games` was wins + losses, so a record with a tie was one game short of the evidence bar."""
        h = midseason_seat([self.row(wins=1, losses=6, ties=1)], SEASON)[1]
        self.assertEqual(h["inputs"]["games"], 8)                    # 1-6-1 is eight games, not seven
        self.assertNotEqual(h["inputs"]["safe"], "7 games played")
        # the same record without the tie is seven games and the bar alone holds him
        self.assertEqual(midseason_seat([self.row(wins=1, losses=6)], SEASON)[1]["inputs"]["safe"],
                         "7 games played")

    def test_the_league_cap_is_three_worst_first(self):
        rows = [self.row(team_id=1, wins=0, losses=8),                       # 2.7
                self.row(team_id=2, wins=1, losses=7),                       # 2.5
                self.row(team_id=3, wins=2, losses=6),                       # 2.3
                self.row(team_id=4, wins=0, losses=8, super_bowl_win=SEASON - 2)]   # 2.7 - 1.0 = 1.7
        out = midseason_seat(rows, SEASON)
        self.assertEqual(sum(1 for h in out.values() if h["fire"]), MIDSEASON_MAX_FIRES)
        self.assertEqual(sorted(t for t, h in out.items() if h["fire"]), [1, 2, 3])
        self.assertTrue(out[4]["inputs"].get("capped"))                       # the worst score is capped
        self.assertFalse(any(h["fire"] for h in midseason_seat(rows, SEASON, max_fires=0).values()))

    def test_jr_then_already_fired_then_idempotent(self):
        jr = midseason_seat([self.row(user_controlled=True)], SEASON)[1]
        self.assertFalse(jr["fire"])
        self.assertEqual(jr["inputs"]["safe"], "JR's team")
        done = midseason_seat([self.row(fired=True)], SEASON)[1]
        self.assertFalse(done["fire"])
        self.assertEqual(done["inputs"]["safe"], "already fired")
        rows = [self.row(team_id=t, wins=0, losses=8) for t in (1, 2)]
        self.assertEqual(midseason_seat(rows, SEASON), midseason_seat(rows, SEASON))

    def test_the_owners_tenure_delta_still_applies(self):
        own = {"min_tenure_delta": 1}
        second = midseason_seat([self.row(start_season=SEASON - 1, owner=own)], SEASON)[1]
        self.assertFalse(second["fire"])                                      # tenure 2 < 2 + 1
        self.assertEqual(second["inputs"]["safe"], "tenure under 3 seasons")
        third = midseason_seat([self.row(start_season=SEASON - 2, owner=own)], SEASON)[1]
        self.assertTrue(third["fire"])
        self.assertEqual(third["inputs"]["owner"]["min_tenure"], 3)

    def test_the_black_monday_phases_are_untouched(self):
        # The shared score helper must not drift: hot_seat's own terms and score are what they were.
        hist = [{"season": SEASON - 2, "wins": 6, "losses": 11, "playoffs": False, "result": "MISSED"},
                {"season": SEASON - 1, "wins": 5, "losses": 12, "playoffs": False, "result": "MISSED"}]
        h = hot_seat([coach(1, 4, 8.0, history=hist)], SEASON, min_fires=0)[1]
        self.assertEqual(h["score"], 2.6)
        self.assertEqual(h["inputs"]["terms"]["record"], 0.9)


class MidseasonWireTests(unittest.TestCase):
    """The weekly step's third phase (coach_hot_seat.run, called by pipeline.weekly_engines.step_coach_hot_seat every week):
    only a firing is written, once, and the two existing phases never decide that coach again."""

    def row(self, team_id=1, wins=0, losses=8, **kw):
        r = coach(team_id, wins, 8.0, start_season=SEASON - 2, **kw)
        r["losses"] = losses
        return r

    class Cur:
        def __init__(self, fired=(), done=()):
            self.fired, self.done, self._rows, self._row = list(fired), list(done), [], None

        def execute(self, q, a=None):
            s = " ".join(str(q).split())
            if s.startswith("SELECT team_id FROM coach_hot_seat WHERE season = %s AND fired"):
                self._rows = [(t,) for t in self.fired]
            elif s.startswith("SELECT team_id FROM coach_hot_seat WHERE season = %s"):
                self._rows = [(t,) for t in self.done]
            else:
                self._rows, self._row = [], (0,)

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return self._row

    def run_with(self, cur, rows, *, mid=True, black_decided=False, ready=False, store):
        from engines import coach_hot_seat as chs
        from engines import owner_context as oc
        with mock.patch.object(oc, "feature_mode", return_value="off"), \
                mock.patch.object(chs, "midseason_ready", return_value=mid), \
                mock.patch.object(chs, "read_rows", return_value=[dict(r) for r in rows]), \
                mock.patch.object(chs, "decided", return_value=black_decided), \
                mock.patch.object(chs, "ready", return_value=ready), \
                mock.patch.object(chs, "_store", side_effect=store) as st, \
                mock.patch.object(chs, "playoff_results", return_value={}):
            rep = chs.run(cur, SEASON, log=lambda *a: None)
        return rep, st

    def test_only_a_firing_is_filed_as_a_midseason_row(self):
        stored = []

        def store(cur, season, phase, rows, decisions, rep, log):
            stored.append((phase, sorted(decisions)))

        cur = self.Cur()
        rep, st = self.run_with(cur, [self.row(1, 0, 8), self.row(2, 4, 4)], store=store)
        self.assertEqual(stored, [("MIDSEASON", [1])])            # 2-4 is not severe, so no receipt row for him
        self.assertEqual(rep["status"], "not ready")              # Black Monday waits for the Wild Card games

    def test_black_monday_never_decides_a_midseason_firing_again(self):
        seen = {}

        def store(cur, season, phase, rows, decisions, rep, log):
            seen.setdefault(phase, []).append(sorted(decisions))

        def fake_hot_seat(rs, season, **kw):
            seen["rows"] = sorted(r["team_id"] for r in rs)
            return {}

        from engines import coach_hot_seat as chs
        cur = self.Cur(fired=(1,), done=(1,))
        with mock.patch.object(chs, "hot_seat", fake_hot_seat):
            rep, st = self.run_with(cur, [self.row(1, 0, 8), self.row(2, 6, 11)], store=store,
                                    black_decided=False, ready=True)
        self.assertEqual(seen["rows"], [2])                       # team 1 was fired mid-season: not read again
        self.assertNotIn("MIDSEASON", seen)                       # and the second run files nothing
        self.assertEqual(seen["BLACK_MONDAY"], [[]])

    def test_midseason_ready_is_the_regular_season_only(self):
        from engines.coach_hot_seat import midseason_ready

        class Week:
            def __init__(self, week, playoffs=0):
                self.row = (week, playoffs)

            def execute(self, q, a=None):
                pass

            def fetchone(self):
                return self.row

        self.assertTrue(midseason_ready(Week(9), SEASON))
        self.assertFalse(midseason_ready(Week(7), SEASON))         # before the evidence bar
        self.assertFalse(midseason_ready(Week(REGULAR_WEEKS), SEASON))   # the Week 18 run is Black Monday's
        self.assertFalse(midseason_ready(Week(9, playoffs=1), SEASON))   # the playoffs have started
        self.assertFalse(midseason_ready(Week(None), SEASON))
