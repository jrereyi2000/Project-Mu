"""engines/depth_chart_engine.py: "Let Staff Set" on synthetic rosters (injuries, scheme fit, eligibility, specialists,
one base start per player, coach terms at 0) and store/load against a fake cursor (no database)."""
import json
import os
import random
import unittest
from collections import Counter

from engines import depth_chart_engine as dce

RATINGS = [
    "Acceleration", "Agility", "Awareness", "BCVision", "BlockShedding", "BreakSack", "BreakTackle", "Carrying",
    "CatchInTraffic", "Catching", "ChangeOfDirection", "DeepRouteRunning", "FinesseMoves", "HitPower",
    "ImpactBlocking", "Injury", "JukeMove", "Jumping", "KickAccuracy", "KickPower", "KickReturn", "LeadBlock",
    "LongSnap", "ManCoverage", "MediumRouteRunning", "PassBlock", "PassBlockFinesse", "PassBlockPower", "PlayAction",
    "PlayRecognition", "PowerMoves", "Press", "Pursuit", "Release", "RunBlock", "RunBlockFinesse", "RunBlockPower",
    "ShortRouteRunning", "SpectacularCatch", "Speed", "SpinMove", "Stamina", "StiffArm", "Strength", "Tackle",
    "ThrowAccuracy", "ThrowAccuracyDeep", "ThrowAccuracyMid", "ThrowAccuracyShort", "ThrowOnTheRun", "ThrowPower",
    "ThrowUnderPressure", "Toughness", "Trucking", "ZoneCoverage",
]
OL = ["PassBlock", "PassBlockFinesse", "PassBlockPower", "RunBlock", "RunBlockFinesse", "RunBlockPower",
      "ImpactBlocking", "Strength", "Awareness"]
DL = ["BlockShedding", "FinesseMoves", "PowerMoves", "Pursuit", "Tackle", "Strength", "PlayRecognition"]
COVER = ["ManCoverage", "ZoneCoverage", "Press", "Speed", "Acceleration", "Agility", "PlayRecognition"]
KEYS = {
    "QB": ["ThrowPower", "ThrowAccuracy", "ThrowAccuracyShort", "ThrowAccuracyMid", "ThrowAccuracyDeep",
           "ThrowOnTheRun", "ThrowUnderPressure", "PlayAction", "Awareness"],
    "HB": ["Speed", "Acceleration", "Agility", "BCVision", "Carrying", "BreakTackle", "JukeMove", "Trucking",
           "ChangeOfDirection", "KickReturn"],
    "FB": ["LeadBlock", "ImpactBlocking", "RunBlock", "Strength", "Carrying", "Trucking"],
    "WR": ["Speed", "Acceleration", "Catching", "ShortRouteRunning", "MediumRouteRunning", "DeepRouteRunning",
           "Release", "CatchInTraffic", "SpectacularCatch", "Agility", "KickReturn"],
    "TE": ["Catching", "RunBlock", "PassBlock", "ShortRouteRunning", "Strength", "CatchInTraffic", "LongSnap"],
    "OL": OL, "C": OL + ["LongSnap"],
    "DE": DL + ["Speed", "Acceleration"], "DT": DL,
    "OLB": ["Tackle", "Pursuit", "PlayRecognition", "ZoneCoverage", "BlockShedding", "Speed", "HitPower"],
    "MLB": ["Tackle", "Pursuit", "PlayRecognition", "ZoneCoverage", "HitPower", "Awareness"],
    "CB": COVER + ["KickReturn", "Catching"], "S": COVER + ["Tackle", "HitPower"],
    "K": ["KickPower", "KickAccuracy"], "P": ["KickPower", "KickAccuracy"], "LS": ["LongSnap", "Strength"],
}
GROUP = {"LT": "OL", "LG": "OL", "RG": "OL", "RT": "OL", "LE": "DE", "RE": "DE", "LOLB": "OLB", "ROLB": "OLB",
         "FS": "S", "SS": "S"}
ARCHETYPES = {
    "QB": ["QB_FieldGeneral", "QB_StrongArm", "QB_Improviser", "QB_Scrambler"],
    "HB": ["HB_PowerBack", "HB_ElusiveBack", "HB_ReceivingBack"], "FB": ["FB_Blocking", "FB_Utility"],
    "WR": ["WR_DeepThreat", "WR_Playmaker", "WR_Physical", "WR_Slot"],
    "TE": ["TE_Blocking", "TE_VerticalThreat", "TE_Possession"],
    "OL": ["OT_PassProtector", "OT_Power", "OT_Agile"], "C": ["C_PassProtector", "C_Power", "C_Agile"],
    "DE": ["DE_SmallerSpeedRusher", "DE_PowerRusher", "DE_RunStopper"],
    "DT": ["DT_NoseTackle", "DT_SpeedRusher", "DT_PowerRusher"], "OLB": ["OLB_PassCoverage", "OLB_RunStopper"],
    "MLB": ["MLB_FieldGeneral", "MLB_PassCoverage", "MLB_RunStopper"], "CB": ["CB_MantoMan", "CB_Slot", "CB_Zone"],
    "S": ["S_Zone", "S_Hybrid", "S_RunSupport"], "K": ["KP_Accurate", "KP_Power"], "P": ["KP_Accurate", "KP_Power"],
    "LS": ["LS_Power", "LS_Accurate"],
}
ROSTER_53 = {"QB": 3, "HB": 4, "FB": 1, "WR": 6, "TE": 3, "LT": 2, "LG": 2, "C": 2, "RG": 2, "RT": 2, "LE": 2,
             "RE": 2, "DT": 4, "LOLB": 2, "MLB": 2, "ROLB": 2, "CB": 5, "FS": 2, "SS": 2, "K": 1, "P": 1, "LS": 1}
EXTRA_65 = {"QB": 1, "HB": 1, "WR": 2, "TE": 1, "LG": 1, "RT": 1, "LE": 1, "DT": 1, "MLB": 1, "CB": 2}


def make_player(pid, pos, rng, overall=None, archetype=None, age=None, **ratings):
    group = GROUP.get(pos, pos)
    ovr = overall if overall is not None else rng.randint(58, 92)
    r = {k: rng.randint(25, 55) for k in RATINGS}
    for k in KEYS[group]:
        r[k] = max(30, min(99, ovr + rng.randint(-6, 6)))
    if pos not in ("LS", "C", "TE"):
        r["LongSnap"] = rng.choice([0, 5, 10])
    r.update(ratings)
    if pos == "LS":
        r["LongSnap"] = max(r["LongSnap"], 80)
    return {"player_id": pid, "position": pos, "archetype": archetype or rng.choice(ARCHETYPES[group]),
            "overall": ovr, "ratings": r, "age": age if age is not None else rng.randint(21, 34),
            "stamina": r["Stamina"]}


def make_roster(counts=ROSTER_53, extra=None, seed=11):
    rng = random.Random(seed)
    roster, pid = [], 1000
    for table in (counts, extra or {}):
        for pos, n in table.items():
            for _ in range(n):
                pid += 1
                roster.append(make_player(pid, pos, rng))
    return roster


def by_id(roster):
    return {p["player_id"]: p for p in roster}


SCHEME = {"offense": "Wide Zone West Coast", "defense": "4-3", "man_coverage": "High"}


class ChartShapeTest(unittest.TestCase):
    def check_chart(self, roster, injuries, scheme):
        chart = dce.staff_depth_chart(roster, scheme, injuries)
        players = by_id(roster)
        healthy = [p for p in roster if not dce.is_out(p["player_id"], injuries)]
        self.assertEqual(list(chart), dce.POSITION_SLOTS)
        for slot, ids in chart.items():
            self.assertTrue(ids, slot)
            self.assertLessEqual(len(ids), 6, slot)
            self.assertEqual(len(ids), len(set(ids)), slot)
            for pid in ids:
                self.assertIsNotNone(dce.eligibility_penalty(slot, players[pid]["position"]),
                                     f"{slot}: {players[pid]['position']} not eligible")
            pool = sum(1 for p in healthy if dce.eligibility_penalty(slot, p["position"]) is not None)
            self.assertEqual(len(ids), min(6, pool), slot)
        return chart

    def test_position_slots_are_maddens_35(self):
        self.assertEqual(len(dce.POSITION_SLOTS), 35)
        self.assertEqual(len(set(dce.POSITION_SLOTS)), 35)
        for slot in ("QB", "KR", "PR", "3DRB", "SLWR", "SLCB", "SUBLB", "RLE", "RRE", "RDT", "LS", "KOS", "PWHB",
                     "GAD", "NT"):
            self.assertIn(slot, dce.POSITION_SLOTS)
        self.assertEqual(set(dce.ELIGIBLE), set(dce.POSITION_SLOTS))
        self.assertEqual(set(dce.BASE_SLOTS) | set(dce.SITUATIONAL_SLOTS), set(dce.POSITION_SLOTS))

    def test_full_chart_53_man_with_injuries_and_scheme(self):
        roster = make_roster()
        qbs = sorted((p for p in roster if p["position"] == "QB"), key=lambda p: -p["overall"])
        injuries = {qbs[0]["player_id"]: {"out": True, "weeks": 3}}
        self.check_chart(roster, injuries, SCHEME)

    def test_full_chart_65_man(self):
        roster = make_roster(extra=EXTRA_65, seed=5)
        self.assertEqual(len(roster), 65)
        chart = self.check_chart(roster, {}, {"offense": "Spread", "defense": "3-4"})
        self.assertEqual(len(chart["WR"]), 6)
        self.assertEqual(len(chart["CB"]), 6)

    def test_empty_scheme_and_no_weights(self):
        roster = make_roster(seed=3)
        chart = dce.staff_depth_chart(roster, {}, {}, weights=None)
        self.assertTrue(all(chart[s] for s in dce.POSITION_SLOTS))


class InjuryTest(unittest.TestCase):
    def test_injured_players_never_appear(self):
        roster = make_roster(seed=21)
        out = [p["player_id"] for p in roster if p["position"] in ("QB", "WR", "LS")][:4]
        injuries = {pid: {"out": True, "weeks": 2} for pid in out}
        playing_hurt = next(p["player_id"] for p in roster if p["position"] == "CB")
        injuries[playing_hurt] = {"out": False, "weeks": 1}
        chart = dce.staff_depth_chart(roster, SCHEME, injuries)
        listed = {pid for ids in chart.values() for pid in ids}
        self.assertFalse(listed & set(out))
        self.assertIn(playing_hurt, listed)

    def test_string_keys_in_injuries(self):
        roster = make_roster(seed=21)
        qb = max((p for p in roster if p["position"] == "QB"), key=lambda p: p["overall"])
        chart = dce.staff_depth_chart(roster, {}, {str(qb["player_id"]): {"out": True, "weeks": 1}})
        self.assertNotIn(qb["player_id"], chart["QB"])


class OrderingTest(unittest.TestCase):
    def test_best_first_by_ovr(self):
        roster = make_roster(seed=8)
        chart = dce.staff_depth_chart(roster, {}, {})
        players = by_id(roster)
        qb = [players[pid]["overall"] for pid in chart["QB"]]
        self.assertEqual(qb, sorted(qb, reverse=True))
        self.assertTrue(all(players[pid]["position"] == "QB" for pid in chart["QB"]))
        hb = [players[pid] for pid in chart["HB"] if players[pid]["position"] == "HB"]
        self.assertEqual([p["overall"] for p in hb], sorted((p["overall"] for p in hb), reverse=True))

    def test_scheme_fit_breaks_close_calls(self):
        rng = random.Random(1)
        base = make_roster(seed=9)
        base = [p for p in base if p["position"] != "QB"]
        general = make_player(1, "QB", rng, overall=80, archetype="QB_FieldGeneral")
        scrambler = make_player(2, "QB", rng, overall=80, archetype="QB_Scrambler")
        roster = base + [general, scrambler]
        self.assertEqual(dce.staff_depth_chart(roster, {"offense": "West Coast"}, {})["QB"][:2], [1, 2])
        self.assertEqual(dce.staff_depth_chart(roster, {"offense": "Spread"}, {})["QB"][:2], [2, 1])

    def test_scheme_fit_is_small(self):
        rng = random.Random(1)
        base = [p for p in make_roster(seed=9) if p["position"] != "QB"]
        better = make_player(1, "QB", rng, overall=84, archetype="QB_Scrambler")
        fit = make_player(2, "QB", rng, overall=80, archetype="QB_FieldGeneral")
        self.assertEqual(dce.staff_depth_chart(base + [better, fit], {"offense": "West Coast"}, {})["QB"][0], 1)

    def test_natural_position_beats_out_of_position(self):
        rng = random.Random(4)
        roster = [p for p in make_roster(seed=4) if p["position"] not in ("FS", "SS")]
        fs = make_player(1, "FS", rng, overall=70)
        roster.append(fs)
        chart = dce.staff_depth_chart(roster, {}, {}, weights=None)
        self.assertEqual(chart["FS"][0], 1)          # CBs pay the out-of-position penalty
        self.assertTrue(all(by_id(roster)[pid]["position"] in ("FS", "SS", "CB") for pid in chart["FS"]))

    def test_slot_archetype_and_3drb(self):
        rng = random.Random(6)
        base = [p for p in make_roster(seed=6) if p["position"] not in ("HB", "WR")]
        power = make_player(1, "HB", rng, overall=85, archetype="HB_PowerBack", Catching=40, PassBlock=35,
                            ShortRouteRunning=40)
        receiver = make_player(2, "HB", rng, overall=78, archetype="HB_ReceivingBack", Catching=90, PassBlock=80,
                               ShortRouteRunning=88)
        wrs = [make_player(10 + i, "WR", rng) for i in range(5)]
        chart = dce.staff_depth_chart(base + [power, receiver] + wrs, {}, {})
        self.assertEqual(chart["HB"][0], 1)
        self.assertEqual(chart["3DRB"][0], 2)
        self.assertTrue(set(chart["3DRB"]) <= {1, 2} | {w["player_id"] for w in wrs})


class SpecialistTest(unittest.TestCase):
    def test_specialists_filled(self):
        roster = make_roster(seed=13)
        players = by_id(roster)
        chart = dce.staff_depth_chart(roster, SCHEME, {})
        self.assertEqual(players[chart["K"][0]]["position"], "K")
        self.assertEqual(players[chart["P"][0]]["position"], "P")
        self.assertEqual(players[chart["LS"][0]]["position"], "LS")
        self.assertIn(players[chart["KOS"][0]]["position"], ("K", "P"))
        for slot in ("KR", "PR"):
            self.assertEqual(len(chart[slot]), 6)
            self.assertTrue(all(players[pid]["position"] in ("HB", "WR", "CB", "FS", "SS", "FB", "TE")
                                for pid in chart[slot]))

    def test_fastest_returner_first(self):
        rng = random.Random(2)
        base = make_roster(seed=2)
        burner = make_player(1, "WR", rng, overall=62, KickReturn=95, Speed=98, Acceleration=97, Agility=94,
                             BCVision=80, Carrying=80, ChangeOfDirection=93)
        chart = dce.staff_depth_chart(base + [burner], {}, {})
        self.assertEqual(chart["KR"][0], 1)
        self.assertEqual(chart["PR"][0], 1)

    def test_long_snapper_falls_back_to_te_or_c(self):
        roster = [p for p in make_roster(seed=17) if p["position"] != "LS"]
        players = by_id(roster)
        chart = dce.staff_depth_chart(roster, {}, {})
        self.assertIn(players[chart["LS"][0]]["position"], ("TE", "C"))

    def test_rush_slots_from_pass_rushers(self):
        roster = make_roster(seed=19)
        players = by_id(roster)
        chart = dce.staff_depth_chart(roster, SCHEME, {})
        for slot in ("RLE", "RRE"):
            self.assertIn(players[chart[slot][0]]["position"], ("LE", "RE", "LOLB", "ROLB"))
        self.assertEqual(players[chart["RDT"][0]]["position"], "DT")


class StartingConflictTest(unittest.TestCase):
    def assert_one_start_each(self, chart, scheme):
        starts = [pid for ids in dce.starters_by_base_slot(chart, scheme).values() for pid in ids]
        self.assertEqual(len(starts), len(set(starts)))

    def test_no_player_starts_twice(self):
        for seed in range(6):
            roster = make_roster(seed=seed)
            for scheme in (SCHEME, {"offense": "Spread", "defense": "3-4"}, {}):
                self.assert_one_start_each(dce.staff_depth_chart(roster, scheme, {}), scheme)

    def test_thin_line_does_not_double_start(self):
        # Only three healthy guards/centers for LG, C, RG plus two tackles: everyone starts once, backups may repeat.
        roster = make_roster(seed=23)
        line = [p["player_id"] for p in roster if p["position"] in ("LG", "RG", "C")]
        injuries = {pid: {"out": True, "weeks": 4} for pid in line[:3]}
        chart = dce.staff_depth_chart(roster, SCHEME, injuries)
        self.assert_one_start_each(chart, SCHEME)
        for slot in ("LG", "C", "RG", "LT", "RT"):
            self.assertTrue(chart[slot])

    def test_starter_counts_follow_front(self):
        self.assertEqual(dce.starter_counts({"defense": "4-3"})["DT"], 2)
        self.assertEqual(dce.starter_counts({"defense": "3-4"})["MLB"], 2)
        self.assertEqual(dce.starter_counts({})["WR"], 3)

    def test_slot_with_no_eligible_player_still_gets_a_starter(self):
        roster = [p for p in make_roster(seed=29) if p["position"] != "QB"]
        chart = dce.staff_depth_chart(roster, {}, {})
        self.assertEqual(len(chart["QB"]), 1)
        self.assert_one_start_each(chart, {})


DEF_BASE = ("LE", "RE", "DT", "LOLB", "MLB", "ROLB", "CB", "FS", "SS")
# The ten defensive slots M-2288/M-2314 count distinct bodies over, and the week-1 roster snapshot the real-roster
# test reads (git-ignored; the test skips without it).
DEF10 = ("CB", "DT", "FS", "LE", "LOLB", "MLB", "NT", "RE", "ROLB", "SS")
REAL_ROSTER = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "data", "tuning", "seasons", "p4n",
                                            "base_mu2026.json"))
# Extra defensive bodies over the 53-man mix, to the 2026 save's measured shape (M-2288: about 30 defensive
# bodies a team — DE 6.4, DT 4.9, LB 6.5, CB 6.0, S 6.1). On the thin 53-man roster the bug shows only weakly.
EXTRA_DEFENCE = {"LE": 2, "RE": 2, "DT": 1, "LOLB": 1, "MLB": 1, "ROLB": 1, "CB": 1, "FS": 2, "SS": 2}


def eligible_at_any(roster, slots):
    return [p["player_id"] for p in roster
            if any(dce.eligibility_penalty(s, p["position"]) is not None for s in slots)]


class DistinctBodyTest(unittest.TestCase):
    """M-2288: every slot's ranked list holds every eligible body, so filling depth straight from it repeated the
    best starters on slot after slot and left defenders off the chart. A base position must list the roster before
    it repeats a body — Madden's own charts list distinct players at every base position, and reuse a body only on
    a situational slot he plays in, or when his group has fewer bodies than slots."""

    def check_a_repeat_means_an_exhausted_pool(self, chart, roster, injuries=None):
        healthy = [p for p in roster if not dce.is_out(p["player_id"], injuries)]
        listed = {pid for slot in dce.BASE_SLOTS for pid in chart[slot]}
        seen = Counter(pid for slot in dce.BASE_SLOTS for pid in chart[slot])
        for slot in dce.BASE_SLOTS:
            repeats = sorted(pid for pid in chart[slot] if seen[pid] > 1)
            if not repeats:
                continue
            pool = set(eligible_at_any(healthy, (slot,)))
            self.assertEqual(sorted(pool - listed), [],
                             f"{slot} repeats {repeats} with eligible bodies off the chart")

    def test_a_deep_defence_lists_every_body_before_repeating_one(self):
        for seed in (5, 11, 23):
            roster = make_roster(extra=EXTRA_DEFENCE, seed=seed)
            for scheme in (SCHEME, {"defense": "3-4"}, {}):
                chart = dce.staff_depth_chart(roster, scheme, {})
                self.check_a_repeat_means_an_exhausted_pool(chart, roster)

    def test_every_healthy_defender_is_on_the_defensive_chart(self):
        roster = make_roster(extra=EXTRA_DEFENCE, seed=5)
        out = [p["player_id"] for p in roster if p["position"] in ("CB", "FS")][:2]
        injuries = {pid: {"out": True, "weeks": 2} for pid in out}
        chart = dce.staff_depth_chart(roster, SCHEME, injuries)
        listed = {pid for slot in DEF_BASE for pid in chart[slot]}
        bodies = {pid for pid in eligible_at_any(roster, DEF_BASE) if not dce.is_out(pid, injuries)}
        self.assertEqual(sorted(bodies - listed), [])
        self.assertEqual(len(listed), len(bodies))

    def test_a_slot_lists_its_own_backups_before_a_repeat(self):
        # M-2314 F1 (JR's ruling, M-2342): behind a base slot's starters, a body of the slot's own group comes
        # before another slot's starter, and the bodies still read best-first within each group — a slot's tail
        # scores rise at most once, at the boundary where the repeats begin (the old re-sort sorted them together,
        # so a neighbouring group's starter landed in front of the slot's own backup).
        roster = make_roster(extra=EXTRA_DEFENCE, seed=5)
        chart = dce.staff_depth_chart(roster, SCHEME, {})
        players = by_id(roster)
        counts = dce.starter_counts(SCHEME)
        starts = {pid for slot in dce.BASE_SLOTS for pid in chart[slot][:counts[slot]]}
        with_own = 0
        for slot in dce.BASE_SLOTS:
            tail = chart[slot][counts[slot]:]
            own = [pid for pid in tail if players[pid]["position"] in dce.ELIGIBLE[slot][0][0]]
            if own:
                with_own += 1
                self.assertNotIn(tail[0], starts, f"{slot}: its first backup starts elsewhere")
            scores = [dce.slot_score(players[pid], slot, SCHEME) for pid in tail]
            rises = [i for i in range(len(scores) - 1) if scores[i] < scores[i + 1]]
            self.assertLessEqual(len(rises), 1, f"{slot}: {scores}")
        self.assertGreater(with_own, 8)      # the shape this is about: most base slots have their own backup

    def test_a_thin_group_repeats_only_after_its_bodies_are_listed(self):
        # A 3-4 with two nose-tackle bodies for six DT slots: both are listed, the pool is exhausted, and only then
        # does another base slot's body fill in.
        roster = [p for p in make_roster(seed=41) if p["position"] not in ("DT", "NT")]
        rng = random.Random(3)
        tackles = [make_player(900 + i, "DT", rng, overall=70 + i) for i in range(2)]
        chart = dce.staff_depth_chart(roster + tackles, {"defense": "3-4"}, {})
        self.assertEqual(len(chart["DT"]), 6)
        self.assertTrue({900, 901} <= set(chart["DT"]), chart["DT"])
        self.check_a_repeat_means_an_exhausted_pool(chart, roster + tackles)

    def test_situational_slots_reuse_a_body_already_on_the_chart(self):
        # RLE/RRE/RDT/NT/SUBLB/SLCB are the roles a starter plays again; only the base positions must not repeat.
        roster = make_roster(extra=EXTRA_DEFENCE, seed=5)
        chart = dce.staff_depth_chart(roster, SCHEME, {})
        base = {pid for slot in dce.BASE_SLOTS for pid in chart[slot]}
        for slot in ("NT", "RDT", "RLE", "RRE", "SUBLB", "SLCB"):
            self.assertIn(chart[slot][0], base, slot)

    def test_starters_are_unchanged_by_the_depth_rule(self):
        # The one-start-per-player pass and the base starter lists are the same as before the depth fix.
        roster = make_roster(seed=47)
        chart = dce.staff_depth_chart(roster, SCHEME, {})
        counts = dce.starter_counts(SCHEME)
        starts = [pid for ids in dce.starters_by_base_slot(chart, SCHEME).values() for pid in ids]
        self.assertEqual(len(starts), len(set(starts)))
        self.assertEqual(sum(counts.values()), len(starts))


def first_backed_by_another_starter(chart, scheme=None):
    """(defensive base slots counted, how many whose first backup already starts at another base slot)."""
    counts = dce.starter_counts(scheme or {})
    starts = {pid for slot in dce.BASE_SLOTS for pid in chart[slot][:counts[slot]]}
    first = [chart[slot][counts[slot]] for slot in DEF_BASE if len(chart[slot]) > counts[slot]]
    return len(first), sum(1 for pid in first if pid in starts)


class BackupOrderTest(unittest.TestCase):
    """M-2314 F1 (JR's ruling, M-2342): behind the starters a base slot lists bodies not yet on the chart before
    it repeats another slot's starter. The second greedy pass charted the right players, but the final re-sort put
    the repeats back in front, because a neighbouring group's starter outscores a real backup even after the
    eligibility penalty (LE1 at RE −1, CB1 at FS −5, MLB at SS −8)."""

    def test_a_fresh_body_comes_before_another_slots_starter(self):
        # seed 5's FS: the depth pass charted 1047 (an FS who starts nowhere) behind FS1, but the re-sort put
        # 1050 — the SS starter — in front of him, because SS's starter outscores a real backup at FS.
        roster = make_roster(seed=5)
        players = by_id(roster)
        chart = dce.staff_depth_chart(roster, {}, {}, weights=None)
        counts = dce.starter_counts({})
        starts = {pid for slot in dce.BASE_SLOTS for pid in chart[slot][:counts[slot]]}
        tail = chart["FS"][counts["FS"]:]
        self.assertNotIn(tail[0], starts, f"FS: {tail[0]} starts at another slot")
        self.assertEqual(players[tail[0]]["position"], "FS")
        self.assertTrue(any(pid in starts for pid in tail[1:]), "the repeat still fills the slot behind him")

    def test_the_measured_roster_shape_is_backed_by_its_own_bodies(self):
        # The shape M-2288 measured (~30 defensive bodies a team): wherever a base slot still has a body of its own
        # group behind the starters, that body is the first backup, and under a tenth of the defensive base slots
        # lead with another slot's starter (Madden's own charts: 2/288; before this fix: 250/288).
        for seed in (5, 11, 23):
            roster = make_roster(extra=EXTRA_DEFENCE, seed=seed)
            players = by_id(roster)
            for scheme in (SCHEME, {"defense": "3-4"}, {}):
                chart = dce.staff_depth_chart(roster, scheme, {})
                counts = dce.starter_counts(scheme)
                starts = {pid for slot in dce.BASE_SLOTS for pid in chart[slot][:counts[slot]]}
                for slot in DEF_BASE:
                    tail = chart[slot][counts[slot]:]
                    if any(players[pid]["position"] in dce.ELIGIBLE[slot][0][0] for pid in tail):
                        self.assertNotIn(tail[0], starts, f"{slot} (seed {seed}, {scheme})")
                slots, elsewhere = first_backed_by_another_starter(chart, scheme)
                self.assertLessEqual(elsewhere, slots // 10, f"seed {seed}, {scheme}")

    @unittest.skipUnless(os.path.exists(REAL_ROSTER),
                         reason="the git-ignored week-1 roster snapshot is absent (data/tuning/seasons/p4n)")
    def test_the_real_2026_rosters_put_a_body_behind_each_starter(self):
        """The brief's real-roster test: DEF10 top-3 distinct averages ≥ 22, and at most 10% of the first
        backups at a defensive base slot start elsewhere (Madden's own chart: 2/288; before F1: 250/288)."""
        with open(REAL_ROSTER, encoding="utf-8") as fh:
            snap = json.load(fh)
        top3, slots, elsewhere = [], 0, 0
        for team in range(32):
            roster, injuries = [], {}
            for p in snap["players"]:
                if p.get("status") != "Signed" or p.get("team_index") != team:
                    continue
                ratings = p.get("ratings") or {}
                roster.append({"player_id": p["pgid"], "position": p.get("position"),
                               "archetype": p.get("archetype"), "overall": p.get("overall"),
                               "ratings": ratings, "age": p.get("age"), "stamina": ratings.get("Stamina")})
                injuries[p["pgid"]] = {"out": (p.get("injury") or {}).get("status") not in ("Uninjured", None),
                                       "weeks": 1}
            chart = dce.staff_depth_chart(roster, {}, injuries)
            top3.append(len({pid for slot in DEF10 for pid in chart[slot][:3]}))
            n, e = first_backed_by_another_starter(chart, {})
            slots, elsewhere = slots + n, elsewhere + e
        self.assertGreaterEqual(sum(top3) / len(top3), 22.0)
        self.assertLessEqual(elsewhere, 0.10 * slots, f"{elsewhere}/{slots} first backups start elsewhere")


class CoachTermTest(unittest.TestCase):
    def test_coach_terms_change_nothing(self):
        roster = make_roster(seed=31)
        base = dce.staff_depth_chart(roster, SCHEME, {})
        for coach in ({"youth_trust": 1.0, "veteran_trust": -1.0}, {"youth_trust": -1.0, "veteran_trust": 1.0}):
            self.assertEqual(dce.staff_depth_chart(roster, SCHEME, {}, coach=coach), base)
            for p in roster:
                self.assertEqual(dce.coach_trust(p, coach), 0.0)
        self.assertEqual(dce.COACH_TRUST_SCALE, 0.0)


class FakeCursor:
    """Records every statement and keeps depth_charts rows in memory."""

    def __init__(self):
        self.calls = []
        self.rows = []
        self._result = []

    def execute(self, sql, params=()):
        self.calls.append((sql, tuple(params)))
        if sql.startswith("DELETE FROM depth_charts"):
            key = tuple(params)
            self.rows = [r for r in self.rows if (r[0], r[1], r[2], r[6]) != key]
        elif sql.startswith("INSERT INTO depth_charts"):
            self.rows.append(tuple(params))
        elif sql.startswith("SELECT position_slot, depth, player_id FROM depth_charts"):
            t, s, w, src = params
            self._result = sorted((r[3], r[4], r[5]) for r in self.rows if (r[0], r[1], r[2], r[6]) == (t, s, w, src))
        else:
            raise AssertionError(f"unexpected SQL: {sql}")

    def executemany(self, sql, seq):
        for params in seq:
            self.execute(sql, params)

    def fetchall(self):
        return list(self._result)


class StoreLoadTest(unittest.TestCase):
    def test_round_trip(self):
        roster = make_roster(seed=37)
        chart = dce.staff_depth_chart(roster, SCHEME, {})
        cur = FakeCursor()
        dce.store(cur, 3, 2034, 5, chart, "MU_COACH")
        self.assertTrue(cur.calls[0][0].startswith("DELETE FROM depth_charts"))
        self.assertEqual(cur.calls[0][1], (3, 2034, 5, "MU_COACH"))
        inserts = [p for sql, p in cur.calls if sql.startswith("INSERT")]
        self.assertEqual(len(inserts), sum(len(v) for v in chart.values()))
        self.assertTrue(all(1 <= p[4] <= 6 and p[6] == "MU_COACH" for p in inserts))
        self.assertEqual(dce.load(cur, 3, 2034, 5, "MU_COACH"), chart)

    def test_store_replaces_only_its_source(self):
        cur = FakeCursor()
        dce.store(cur, 3, 2034, 5, {"QB": [1, 2, 3]}, "MADDEN")
        dce.store(cur, 3, 2034, 5, {"QB": [9, 8]}, "JR")
        dce.store(cur, 3, 2034, 5, {"QB": [2, 1]}, "MADDEN")
        self.assertEqual(dce.load(cur, 3, 2034, 5, "MADDEN")["QB"], [2, 1])
        self.assertEqual(dce.load(cur, 3, 2034, 5, "JR")["QB"], [9, 8])
        self.assertEqual(dce.load(cur, 3, 2034, 6, "JR"), {})
        loaded = dce.load(cur, 3, 2034, 5, "JR")
        self.assertEqual(list(loaded), dce.POSITION_SLOTS)
        self.assertEqual(loaded["KR"], [])

    def test_store_validates(self):
        cur = FakeCursor()
        with self.assertRaises(ValueError):
            dce.store(cur, 3, 2034, 5, {"QB": [1]}, "CPU")
        with self.assertRaises(ValueError):
            dce.store(cur, 3, 2034, 5, {"WR1": [1]}, "JR")
        with self.assertRaises(ValueError):
            dce.store(cur, 3, 2034, 5, {"WR": list(range(7))}, "JR")
        with self.assertRaises(ValueError):
            dce.load(cur, 3, 2034, 5, "CPU")
        self.assertEqual(cur.calls, [])


if __name__ == "__main__":
    unittest.main()
