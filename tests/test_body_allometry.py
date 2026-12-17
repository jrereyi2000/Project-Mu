"""
tests/test_body_allometry.py: stature sampling and the segment solver.

Height and fat sampling stay inside their bounds and follow the band mean;
`derive` is pure and deterministic, fills every measurement block, and moves the
neighbouring parts the right way (taller -> longer legs, wider hips -> wider
thighs, bigger cup -> bigger chest, more muscle -> thicker arms), with the parts
clamped so one extreme cannot leave a floating neighbour.
"""
import unittest

from headshots.body import allometry, constraints, latents, tables


class HeightCase(unittest.TestCase):
    def test_height_inside_bounds_and_ordered(self):
        import random
        rng = random.Random(3)
        short = [allometry.height_for(15, "female", rng) for _ in range(200)]
        tall = [allometry.height_for(25, "male", rng) for _ in range(200)]
        self.assertTrue(all(tables.HEIGHT_BOUNDS[0] <= v <= tables.HEIGHT_BOUNDS[1] for v in short + tall))
        self.assertLess(sum(short) / len(short), sum(tall) / len(tall))
        self.assertAlmostEqual(sum(tall) / len(tall), tables.HEIGHT_MEAN["25-39"][1], delta=2.5)

    def test_body_fat_inside_bounds_and_sexed(self):
        import random
        rng = random.Random(7)
        women = [allometry.body_fat_for(30, "female", rng) for _ in range(200)]
        men = [allometry.body_fat_for(30, "male", rng) for _ in range(200)]
        self.assertTrue(all(tables.BODY_FAT_BOUNDS[0] <= v <= tables.BODY_FAT_BOUNDS[1] for v in women + men))
        self.assertGreater(sum(women) / len(women), sum(men) / len(men))


class DeriveCase(unittest.TestCase):
    def profile(self, **pins):
        return latents.draw("allometry", pins.get("sex", "female"), pins.get("age", 25),
                            pins.get("curve", "natural"))

    def test_every_measurement_present(self):
        m = self.profile()["measurements"]
        for key in ("height_cm", "weight_kg", "bmi", "bust_in", "underbust_in",
                    "waist_in", "hip_in", "shoulder_in", "inseam_in", "thigh_in",
                    "calf_in", "ankle_in", "cup", "ratios", "whr"):
            self.assertIn(key, m)

    def test_derive_is_deterministic(self):
        first = latents.draw("same", "female", 22, "glam")
        second = latents.draw("same", "female", 22, "glam")
        self.assertEqual(first["measurements"], second["measurements"])

    def test_derive_twice_is_identical(self):
        import copy
        profile = copy.deepcopy(latents.draw("idem", "female", 30, "bbl"))
        allometry.derive(profile)
        once = dict(profile["measurements"])
        allometry.derive(profile)
        self.assertEqual(profile["measurements"], once)

    def test_allometry_does_not_draw(self):
        profile = latents.draw("pure", "male", 30, "natural")
        before = {key: profile[key] for key in ("meta", "frame", "regions", "composition")}
        allometry.derive(profile)
        after = {key: profile[key] for key in ("meta", "frame", "regions", "composition")}
        self.assertEqual(before, after)

    def _width(self, profile, key):
        return profile["measurements"][key]

    def base(self, slug="mono") -> dict:
        """One drawn body, deep-copied, so only the pinned axis differs."""
        import copy
        return copy.deepcopy(latents.draw(slug, "female", 25, "natural"))

    def test_taller_is_longer_and_bigger(self):
        short, tall = self.base(), self.base()
        short["stature"]["height_cm"], tall["stature"]["height_cm"] = 150.0, 180.0
        allometry.derive(short)
        allometry.derive(tall)
        self.assertLess(self._width(short, "inseam_cm"), self._width(tall, "inseam_cm"))
        self.assertLess(self._width(short, "shoulder_cm"), self._width(tall, "shoulder_cm"))
        self.assertLess(short["measurements"]["weight_kg"], tall["measurements"]["weight_kg"])

    def test_wider_hips_widen_thighs(self):
        narrow, wide = self.base(), self.base()
        narrow["regions"]["hip_width"] = "very_narrow"
        wide["regions"]["hip_width"] = "very_wide"
        allometry.derive(narrow)
        allometry.derive(wide)
        self.assertLess(self._width(narrow, "hip_width_cm"), self._width(wide, "hip_width_cm"))
        self.assertLess(self._width(narrow, "thigh_width_cm"), self._width(wide, "thigh_width_cm"))

    def test_bigger_cup_bigger_chest(self):
        small, large = self.base(), self.base()
        small["regions"]["bust_size"] = "A"
        large["regions"]["bust_size"] = "F"
        allometry.derive(small)
        allometry.derive(large)
        self.assertLess(small["measurements"]["bust_in"], large["measurements"]["bust_in"])

    def test_more_muscle_thicker_arms(self):
        soft, straight, hard = self.base(), self.base(), self.base()
        soft["composition"]["muscle_mass"] = "very_low"
        straight["composition"]["muscle_mass"] = "average"
        hard["composition"]["muscle_mass"] = "very_high"
        for profile in (soft, straight, hard):
            allometry.derive(profile)
        self.assertLess(soft["measurements"]["upper_arm_cm"], straight["measurements"]["upper_arm_cm"])
        self.assertLess(straight["measurements"]["upper_arm_cm"], hard["measurements"]["upper_arm_cm"])

    def test_higher_glute_projection_is_deeper(self):
        flat, shelf = self.base(), self.base()
        flat["regions"]["glute_projection"] = "flat"
        shelf["regions"]["glute_projection"] = "shelf"
        allometry.derive(flat)
        allometry.derive(shelf)
        self.assertLess(self._width(flat, "glute_depth_cm"), self._width(shelf, "glute_depth_cm"))

    def test_girths_come_from_widths(self):
        profile = latents.draw("girth", "female", 25, "natural")
        m = profile["measurements"]
        before = allometry._perimeter(m["waist_width_cm"], m["waist_depth_cm"]) * allometry.FORM["waist"]
        self.assertAlmostEqual(m["waist_cm"], round(before, 1), delta=0.2)
        self.assertAlmostEqual(m["waist_in"], round(m["waist_cm"] / 2.54, 2), delta=0.02)

    def test_parts_are_clamped(self):
        profile = latents.draw("clamp", "female", 25, "anime_max")
        m = profile["measurements"]
        height = m["height_cm"]
        self.assertLessEqual(m["waist_width_cm"], 0.26 * height + 0.01)
        self.assertLessEqual(m["hip_width_cm"], 0.30 * height + 0.01)
        self.assertLessEqual(m["bust_cm"], 165.0)
        self.assertGreaterEqual(m["underbust_cm"], 53.0)

    def test_ratios_match_their_measurements(self):
        m = latents.draw("ratios", "female", 25, "glam")["measurements"]
        self.assertAlmostEqual(m["whr"], round(m["waist_cm"] / m["hip_cm"], 3), delta=0.002)
        self.assertAlmostEqual(m["bust_waist"], round(m["bust_cm"] / m["waist_cm"], 3), delta=0.002)


if __name__ == "__main__":
    unittest.main()
