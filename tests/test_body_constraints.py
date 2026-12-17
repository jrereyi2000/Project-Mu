"""
tests/test_body_constraints.py: hard bounds, coupling, repair and coherence.

A real curve profile passes; an exploded body is rejected with a reason, and the
nearest-feasible repair brings it back. Repair is deterministic, bounded and
idempotent, and the coherence score falls with the violations it counts.
"""
import copy
import unittest

from headshots.body import allometry, constraints, latents


def drawn(**pins) -> dict:
    return latents.draw(pins.get("slug", "constraints"), pins.get("sex", "female"),
                        pins.get("age", 24), pins.get("curve", "natural"))


def exploded() -> dict:
    """A body that has been torn apart on purpose."""
    profile = copy.deepcopy(drawn(curve="natural"))
    m = profile["measurements"]
    m["waist_width_cm"] = 9.0
    m["hip_width_cm"] = 52.0
    m["glute_depth_cm"] = 11.0
    m["thigh_width_cm"] = 33.0
    m["thigh_depth_cm"] = 6.0
    m["knee_width_cm"] = 20.0
    m["calf_width_cm"] = 5.0
    m["ankle_width_cm"] = 11.0
    m["bust_cm"], m["bust_in"] = 30.0, 11.8
    m["weight_kg"] = 20.0
    return profile


class ValidateCase(unittest.TestCase):
    def test_natural_body_passes(self):
        self.assertEqual(constraints.validate(drawn()), [])

    def test_anime_max_passes(self):
        profile = drawn(curve="anime_max")
        self.assertEqual(constraints.validate(profile), [])
        self.assertGreaterEqual(profile["constraints"]["coherence"], 0.9)

    def test_exploded_body_rejected_with_reasons(self):
        problems = constraints.validate(exploded())
        self.assertTrue(problems)
        joined = " | ".join(problems)
        self.assertIn("ratio", joined)
        self.assertIn("outside", joined)

    def test_individual_width_bounds(self):
        profile = copy.deepcopy(drawn())
        profile["measurements"]["waist_width_cm"] = 99.0
        self.assertTrue(any("waist_width_cm" in p for p in constraints.validate(profile)))

    def test_coherence_falls_with_violations(self):
        good = drawn(curve="anime_max")
        bad = exploded()
        self.assertLess(constraints.coherence(bad), constraints.coherence(good))
        self.assertGreaterEqual(constraints.coherence(bad), 0.0)
        self.assertLessEqual(constraints.coherence(good), 1.0)

    def test_age_disagreement_reported(self):
        profile = copy.deepcopy(drawn(age=20))
        profile["meta"]["menopause"] = "post"
        self.assertTrue(any("menopause" in p for p in constraints.validate(profile)))

    def test_incoherent_pair_reported(self):
        profile = copy.deepcopy(drawn())
        profile["regions"]["hip_width"] = "very_narrow"
        profile["regions"]["hip_shape"] = "saddlebag"
        self.assertTrue(any("saddlebag" in p for p in constraints.validate(profile)))


class RepairCase(unittest.TestCase):
    def test_repair_makes_an_exploded_body_feasible(self):
        profile = exploded()
        repaired, repairs = constraints.repair(profile)
        self.assertTrue(repairs)
        self.assertEqual(constraints.validate(repaired), [])

    def test_repair_is_deterministic(self):
        first, first_repairs = constraints.repair(exploded())
        second, second_repairs = constraints.repair(exploded())
        self.assertEqual(first_repairs, second_repairs)
        self.assertEqual(first["measurements"], second["measurements"])

    def test_repair_of_a_clean_body_changes_little(self):
        profile = drawn(curve="anime_max")
        before = dict(profile["measurements"])
        constraints.repair(profile)
        moved = [key for key, value in before.items()
                 if isinstance(value, (int, float))
                 and abs(float(value) - float(profile["measurements"].get(key) or 0)) > 0.01]
        self.assertLessEqual(len(moved), 5)

    def test_repair_clamps_hard_bounds(self):
        profile = copy.deepcopy(drawn())
        profile["measurements"]["hip_in"] = 300.0
        profile["measurements"]["weight_kg"] = 5.0
        repaired, repairs = constraints.repair(profile)
        self.assertLessEqual(repaired["measurements"]["hip_in"], 75.0)
        self.assertGreaterEqual(repaired["measurements"]["weight_kg"], 35.0)
        self.assertTrue(repairs)

    def test_repair_leaves_a_feasible_body_feasible(self):
        repaired, _ = constraints.repair(exploded())
        self.assertEqual(constraints.validate(repaired), [])
        again, _ = constraints.repair(repaired)
        self.assertEqual(constraints.validate(again), [])

    def test_repair_names_what_it_did(self):
        _, repairs = constraints.repair(exploded())
        self.assertTrue(all(isinstance(item, str) and item for item in repairs))


if __name__ == "__main__":
    unittest.main()
