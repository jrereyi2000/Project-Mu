"""Tests for the franchise repack spike scripts and reference docs (M-2663 F1-F4)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD_SCRIPT = os.path.join(ROOT, "data", "p4", "build_franchise_spike_recipe.py")
VERIFY_SCRIPT = os.path.join(ROOT, "data", "p4", "verify_franchise_spike_readback.py")
SPIKE_RECIPE = os.path.join(ROOT, "data", "mod_builds", "franchise_spike_b3487916", "recipe.json")
READ22_PATH = os.path.join(ROOT, "data", "p4", "read22", "sb22_supersim_read.json")


class TestSpikeDocs(unittest.TestCase):
    def _read(self, relpath):
        with open(os.path.join(ROOT, relpath), encoding="utf-8") as fh:
            return fh.read()

    def test_f1_docs_distinguish_supersim_ebx_from_full_franchisemod(self):
        spike_doc = self._read("docs/reference/FRANCHISE_REPACK_SPIKE.md")
        mod_building = self._read("docs/reference/MOD_BUILDING.md")
        spec = self._read("PROJECT_SPEC.md")

        # Must not describe 159 as the whole Sabos release without scope qualification
        self.assertNotIn("A Sabos release is 159 franchise records we do not control.", spike_doc)
        self.assertNotIn("the whole 2.2 replacement set", spike_doc)
        self.assertIn("157", spike_doc)
        self.assertIn("supersim", spike_doc.lower())
        self.assertIn(".ftc", spike_doc)

        self.assertNotIn("all 159 assets 2.2 replaces", mod_building)
        self.assertIn("157", mod_building)

        self.assertIn("157", spec)
        self.assertIn("supersim", spec)

    def test_f2_receiver_routes_table_sums_to_92(self):
        spike_doc = self._read("docs/reference/FRANCHISE_REPACK_SPIKE.md")
        self.assertNotIn("`supersim_receiver_routes/…` | 30 | 30 |", spike_doc)
        self.assertIn("`supersim_receiver_routes/…` | 31 | 31 |", spike_doc)

    def test_f3_install_and_building_receipts_match_disk(self):
        install_doc = self._read("docs/MOD_INSTALL.md")
        mod_building = self._read("docs/reference/MOD_BUILDING.md")

        self.assertNotIn("~58–67 s", install_doc)
        self.assertIn("~50–58 s", install_doc)
        self.assertNotIn(
            "`TITLE_SCREEN` (`PRESS ANY BUTTON`) → `ACCOUNT_ERROR` (MMC's notice) → Space on its OK → `FRANCHISE_LANDING`; four looks (`data/pilot_runs/2026-11-24_2036_new_build_catalog_check/`)",
            install_doc,
        )
        self.assertIn("manifest.json", install_doc)
        self.assertIn("manifest.json", mod_building)

    def test_f4_spike_doc_info_timing_consistent(self):
        spike_doc = self._read("docs/reference/FRANCHISE_REPACK_SPIKE.md")
        self.assertNotIn("`info` 24 s", spike_doc)
        self.assertNotIn("| harness `info` | 24 s | 24 s |", spike_doc)


@unittest.skipUnless(
    os.path.exists(BUILD_SCRIPT) and os.path.exists(VERIFY_SCRIPT),
    "data/p4 scripts are git-ignored local files",
)
class TestSpikeScripts(unittest.TestCase):
    def test_f4_build_help_does_not_overwrite_recipe(self):
        before_bytes = None
        before_mtime = None
        if os.path.exists(SPIKE_RECIPE):
            with open(SPIKE_RECIPE, "rb") as fh:
                before_bytes = fh.read()
            before_mtime = os.stat(SPIKE_RECIPE).st_mtime_ns
        res = subprocess.run(
            [sys.executable, BUILD_SCRIPT, "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("usage:", res.stdout.lower())
        if before_bytes is not None:
            with open(SPIKE_RECIPE, "rb") as fh:
                self.assertEqual(fh.read(), before_bytes)
            self.assertEqual(os.stat(SPIKE_RECIPE).st_mtime_ns, before_mtime)

    def test_f4_build_missing_asset_and_stats_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_read22 = os.path.join(tmp, "bad_read22.json")
            with open(bad_read22, "w") as fh:
                json.dump({"assets": []}, fh)
            out_recipe = os.path.join(tmp, "recipe.json")
            res = subprocess.run(
                [sys.executable, BUILD_SCRIPT, "--read22", bad_read22, "--out", out_recipe],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertNotIn("KeyError", res.stderr)
            self.assertFalse(os.path.exists(out_recipe))

    def test_f4_verify_help_and_missing_json_arg(self):
        res_help = subprocess.run(
            [sys.executable, VERIFY_SCRIPT, "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res_help.returncode, 0, res_help.stderr)
        self.assertIn("usage:", res_help.stdout.lower())

        res_bad = subprocess.run(
            [sys.executable, VERIFY_SCRIPT, "some_dir", "--json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(res_bad.returncode, 0)
        self.assertNotIn("IndexError", res_bad.stderr)

    def test_f4_verify_marker_requires_matching_intended_and_handles_missing_read22(self):
        with tempfile.TemporaryDirectory() as tmp:
            builds_dir = os.path.join(tmp, "builds")
            slug_dir = os.path.join(builds_dir, "test_slug")
            parsed_dir = os.path.join(tmp, "parsed")
            os.makedirs(slug_dir)
            os.makedirs(parsed_dir)

            asset_known = "football/attribsys/data/supersim_fatigue/supersim_fatigue/supersim_fatigue"
            asset_unknown = "football/attribsys/data/supersim_custom/supersim_custom/supersim_custom"
            recipe = {
                "slug": "test_slug",
                "title": "Test",
                "author": "Test",
                "version": "1.0",
                "ops": [
                    {"op": "ebx-set", "asset": asset_known, "path": "PlayerTackleFatigue", "value": 0.042},
                    {"op": "ebx-set", "asset": asset_unknown, "path": "Foo", "value": 1.5},
                ],
            }
            with open(os.path.join(slug_dir, "recipe.json"), "w") as fh:
                json.dump(recipe, fh)
            # Applied pack returned Sabos value (0.05) instead of marker (0.042)
            with open(os.path.join(parsed_dir, "00_fatigue.json"), "w") as fh:
                json.dump({"asset": asset_known, "root": {"PlayerTackleFatigue": 0.05}}, fh)
            with open(os.path.join(parsed_dir, "01_custom.json"), "w") as fh:
                json.dump({"asset": asset_unknown, "root": {"Foo": 1.5}}, fh)

            out_json = os.path.join(tmp, "out.json")
            res = subprocess.run(
                [
                    sys.executable, VERIFY_SCRIPT,
                    parsed_dir, "test_slug",
                    "--builds-dir", builds_dir,
                    "--json", out_json,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertNotIn("KeyError", res.stderr)
            report = json.load(open(out_json))
            # Marker was NOT actually applied (got 0.05 == sabos != 0.042), so marker count must be 0
            self.assertEqual(report["summary"]["ops_off_2_2_value"], 0)
            self.assertFalse(report["summary"]["ok"])

    def test_batch_b_159_supersim_recipe_and_readback(self):
        recipe_path = os.path.join(ROOT, "data", "mod_builds", "franchise_supersim_b3487916", "recipe.json")
        if not os.path.exists(recipe_path):
            self.skipTest("franchise_supersim_b3487916 build not present locally")
        recipe = json.load(open(recipe_path, encoding="utf-8"))
        assets = {o["asset"].lower() for o in recipe["ops"]}
        self.assertEqual(len(assets), 157)
        self.assertEqual(len(recipe["ops"]), 2184)
        self.assertTrue(all(o["path"] != "Name" for o in recipe["ops"]))
        ptf = [o["value"] for o in recipe["ops"] if o["path"] == "PlayerTackleFatigue"]
        self.assertEqual(ptf, [0.05])

        check_path = os.path.join(ROOT, "data", "mod_builds", "franchise_supersim_b3487916", "check.json")
        if os.path.exists(check_path):
            chk = json.load(open(check_path, encoding="utf-8"))
            self.assertTrue(chk["ok"])
            self.assertEqual(chk["resources"], 162)

        rb_path = os.path.join(ROOT, "data", "p4", "readback_supersim", "readback.json")
        if os.path.exists(rb_path):
            rb = json.load(open(rb_path, encoding="utf-8"))
            self.assertTrue(rb["summary"]["ok"])
            self.assertEqual(rb["summary"]["ops"], 2184)
            self.assertEqual(rb["summary"]["ops_matching_intended"], 2184)
            self.assertEqual(rb["summary"]["ops_carrying_2_2_value"], 2184)
            self.assertEqual(rb["summary"]["ops_off_2_2_value"], 0)


if __name__ == "__main__":
    unittest.main()
