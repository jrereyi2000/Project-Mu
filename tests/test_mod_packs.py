"""
tests/test_mod_packs.py: Unit tests for pipeline/mod_packs.py (per-game MMC mod packs, docs/MOD_INSTALL.md §4).
Covers broadcast windows from kickoff, October BCA dates, crowd score and tiers, pack string parsing, which
mods a game switches (presentation, music, scorebug, logos, crowd, ball) and the config write. No database.
"""
import json
import os
import tempfile
from pathlib import Path
import unittest
from unittest import mock

import pytest

from pipeline import mod_packs as mp

BASE = [
    ("MUTRemover1.6.fbmod", True),
    ("BCA Pink Oct.fbmod", False),
    ("Mudded Wilson NFL BALL.fbmod", True),
    ("No VRAM Warning.fbmod", True),
    ("m27_SNF_presentation_mod_2.3.fbmod", False),
    ("m27_MNF_Presentation_mod_2.3.fbmod", False),
    ("m27_TNF_Presentation_mod_2.3.fbmod", True),
    ("m27_FOX_Presentation_mod_2.3.fbmod", False),
    ("m27_CBS_presentation_mod_2.3.1.fbmod", False),
    ("RealBroadcastMusicFOXPrimetime1.4.fbmod", False),
    ("Fox NFL Team Logos 1.4.fbmod", False),
    ("M27_NFLScorebugs_FOX_v3.fbmod", True),
    ("RealBroadcastMusicCBSPrimetime1.4.fbmod", False),
    ("Cbs NFL Team Logos 1.4.fbmod", False),
    ("M27_NFLScorebugs_CBS_v3.fbmod", True),
    ("Madden 27 Stadium Experience Mod (2.3).fbmod", True),
    ("Dynamic Crowd Density - Tier 1 (80%).fbmod", False),
    ("Dynamic Crowd Density - Tier 2 (70%).fbmod", True),
    ("Dynamic Crowd Density - Tier 3 (60%).fbmod", False),
    ("Dynamic Crowd Density - Tier 4 (40%).fbmod", False),
    ("Special Teams Formations.fbmod", True),
]


def game(**kw):
    g = dict(id=1, season=2036, week=2, game_time="Sun 1:00 PM", game_type="REGULAR_SEASON", home="NYG",
             away="PHI", away_conference="NFC", division_game=False, home_pop_pct=0.5, away_pop_pct=0.5,
             home_form=0.5)
    g.update(kw)
    return mp.GameInfo(**g)


def on(entries):
    return {n for n, e in entries if e}


class WindowTest(unittest.TestCase):
    def test_primetime_slots(self):
        self.assertEqual(mp.broadcast_window("Thu 8:20 PM", "AFC"), "TNF")
        self.assertEqual(mp.broadcast_window("Mon 8:30 PM", "AFC"), "MNF")
        self.assertEqual(mp.broadcast_window("Mon 10:15 PM", "NFC"), "MNF")
        self.assertEqual(mp.broadcast_window("Sun 8:20 PM", "NFC"), "SNF")
        self.assertEqual(mp.broadcast_window("Sun 6:40 PM", "AFC"), "SNF")   # playoff Sunday evening
        self.assertEqual(mp.broadcast_window("Sat 8:15 PM", "AFC"), "SNF")

    def test_afternoon_follows_road_conference(self):
        self.assertEqual(mp.broadcast_window("Sun 1:00 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Sun 4:25 PM", "NFC"), "FOX")
        self.assertEqual(mp.broadcast_window("Thu 4:15 PM", "AFC"), "CBS")   # Thanksgiving afternoon
        self.assertEqual(mp.broadcast_window("Sat 4:40 PM", "NFC"), "FOX")

    def test_unknown_time_is_sunday_afternoon(self):
        self.assertEqual(mp.broadcast_window("", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window(None, "NFC"), "FOX")

    def test_thursday_evening_boundary(self):
        # Thanksgiving-like Thursday afternoon stays on the road-conference rule; 18:00 is TNF.
        self.assertEqual(mp.broadcast_window("Thu 4:15 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Thu 4:15 PM", "NFC"), "FOX")
        self.assertEqual(mp.broadcast_window("Thu 12:30 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Thu 12:30 PM", "NFC"), "FOX")
        self.assertEqual(mp.broadcast_window("Thu 5:59 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Thu 5:59 PM", "NFC"), "FOX")
        self.assertEqual(mp.broadcast_window("Thu 6:00 PM", "AFC"), "TNF")
        self.assertEqual(mp.broadcast_window("Thu 6:00 PM", "NFC"), "TNF")
        self.assertEqual(mp.broadcast_window("Thu 8:20 PM", "NFC"), "TNF")

    def test_saturday_sunday_evening_boundary(self):
        self.assertEqual(mp.broadcast_window("Sun 5:59 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Sun 5:59 PM", "NFC"), "FOX")
        self.assertEqual(mp.broadcast_window("Sun 6:00 PM", "AFC"), "SNF")
        self.assertEqual(mp.broadcast_window("Sun 6:00 PM", "NFC"), "SNF")
        self.assertEqual(mp.broadcast_window("Sat 5:59 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Sat 5:59 PM", "NFC"), "FOX")
        self.assertEqual(mp.broadcast_window("Sat 6:00 PM", "AFC"), "SNF")
        self.assertEqual(mp.broadcast_window("Sat 6:00 PM", "NFC"), "SNF")

    def test_monday_any_time_is_mnf(self):
        self.assertEqual(mp.broadcast_window("Mon 1:00 PM", "AFC"), "MNF")
        self.assertEqual(mp.broadcast_window("Mon 8:30 PM", "AFC"), "MNF")
        self.assertEqual(mp.broadcast_window("Mon 10:15 PM", "NFC"), "MNF")

    def test_unknown_or_malformed_time_is_sunday_afternoon(self):
        for value in ("", None, "Sun", "garbage", "Sun 25:99", "Sun 1:00"):
            self.assertEqual(mp.broadcast_window(value, "AFC"), "CBS", value)
            self.assertEqual(mp.broadcast_window(value, "NFC"), "FOX", value)

    def test_afternoon_and_playoff_evening_follow_road_conference_and_time(self):
        # broadcast_window itself sees only day/time, so a playoff Sunday evening is SNF by time.
        self.assertEqual(mp.broadcast_window("Sun 1:00 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Sun 1:00 PM", "NFC"), "FOX")
        self.assertEqual(mp.broadcast_window("Sun 4:25 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Sun 4:25 PM", "NFC"), "FOX")
        self.assertEqual(mp.broadcast_window("Sun 1:00 PM", ""), "FOX")
        self.assertEqual(mp.broadcast_window("Sat 4:40 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Sun 6:30 PM", "AFC"), "SNF")
        self.assertEqual(mp.broadcast_window("Sun 6:40 PM", "NFC"), "SNF")

    def test_holiday_afternoon_and_night_follow_weekday_time_rule(self):
        # Thanksgiving-style Thursday: afternoon uses the away conference, night is TNF.
        self.assertEqual(mp.broadcast_window("Thu 4:30 PM", "AFC"), "CBS")
        self.assertEqual(mp.broadcast_window("Thu 4:30 PM", "NFC"), "FOX")
        self.assertEqual(mp.broadcast_window("Thu 8:20 PM", "AFC"), "TNF")
        # Halloween/Christmas have no separate rule here: only weekday and time matter.
        self.assertEqual(mp.broadcast_window("Thu 8:15 PM", "NFC"), "TNF")    # holiday Thursday night
        self.assertEqual(mp.broadcast_window("Sun 1:00 PM", "AFC"), "CBS")    # holiday Sunday afternoon
        self.assertEqual(mp.broadcast_window("Sat 1:00 PM", "NFC"), "FOX")    # holiday Saturday afternoon
        self.assertEqual(mp.broadcast_window("Sat 8:15 PM", "AFC"), "SNF")    # holiday Saturday night

    def test_october(self):
        # 2036 week 1 opens Thu Sep 4: week 5 Sunday is Oct 5, week 4 Sunday is Sep 28, week 9 Sunday Nov 2
        self.assertTrue(mp.is_october(2036, 5, "Sun 1:00 PM"))
        self.assertFalse(mp.is_october(2036, 4, "Sun 1:00 PM"))
        self.assertFalse(mp.is_october(2036, 9, "Sun 1:00 PM"))
        self.assertTrue(mp.is_october(2036, 9, "Thu 8:20 PM"))               # Thu Oct 30


class CrowdTest(unittest.TestCase):
    def test_score_weights_and_bonuses(self):
        g = game(home_pop_pct=1.0, home_form=1.0, away_pop_pct=1.0)
        self.assertEqual(mp.crowd_score(g, "FOX"), 100)
        self.assertEqual(mp.crowd_score(game(division_game=True), "FOX"), 50 + mp.DIVISION_BONUS)
        self.assertEqual(mp.crowd_score(game(), "SNF"), 50 + mp.PRIMETIME_BONUS)
        self.assertEqual(mp.crowd_score(game(week=16), "FOX"), 50 + mp.RACE_BONUS)
        self.assertEqual(mp.crowd_score(game(week=16, home_form=0.4), "FOX"), 47)   # no race bonus under .500

    def test_tiers(self):
        self.assertEqual(mp.crowd_tier(game(game_type="WILD_CARD"), "FOX"), ("FULL", None))
        self.assertEqual(mp.crowd_tier(game(home_pop_pct=1, home_form=1, away_pop_pct=1), "FOX")[0], "FULL")
        self.assertEqual(mp.crowd_tier(game(), "FOX")[0], 2)                         # 50
        self.assertEqual(mp.crowd_tier(game(home_pop_pct=0, home_form=0, away_pop_pct=0), "FOX")[0], 4)

    def test_form_blends_last_season_early(self):
        now, last = {7: (1.0, 1)}, {7: (4.0, 17)}
        self.assertAlmostEqual(mp.form(7, now, last), (1 + 3 * 4 / 17) / 4)
        self.assertAlmostEqual(mp.form(7, {7: (3.0, 4)}, last), 0.75)
        self.assertAlmostEqual(mp.form(8, {}, {}), 0.5)


class PackTest(unittest.TestCase):
    def test_parse_and_format_round_trip(self):
        text = "a.fbmod:True|b c (1).fbmod:False"
        self.assertEqual(mp.parse_pack(text), [("a.fbmod", True), ("b c (1).fbmod", False)])
        self.assertEqual(mp.format_pack(mp.parse_pack(text)), text)
        self.assertEqual(mp.parse_pack(""), [])

    def test_cbs_game(self):
        c = mp.Choice("CBS", 1, 70.0, False)
        got = on(mp.build_pack(BASE, c))
        self.assertTrue({"m27_CBS_presentation_mod_2.3.1.fbmod", "RealBroadcastMusicCBSPrimetime1.4.fbmod",
                         "M27_NFLScorebugs_CBS_v3.fbmod", "Cbs NFL Team Logos 1.4.fbmod",
                         "Dynamic Crowd Density - Tier 1 (80%).fbmod", "Mudded Wilson NFL BALL.fbmod"} <= got)
        self.assertFalse(got & {"m27_TNF_Presentation_mod_2.3.fbmod", "M27_NFLScorebugs_FOX_v3.fbmod",
                                "Dynamic Crowd Density - Tier 2 (70%).fbmod", "BCA Pink Oct.fbmod"})

    def test_primetime_uses_fox_bug_and_no_network_music(self):
        got = on(mp.build_pack(BASE, mp.Choice("SNF", "FULL", None, True)))
        self.assertTrue({"m27_SNF_presentation_mod_2.3.fbmod", "M27_NFLScorebugs_FOX_v3.fbmod",
                         "Fox NFL Team Logos 1.4.fbmod", "BCA Pink Oct.fbmod"} <= got)
        self.assertFalse(got & {"RealBroadcastMusicFOXPrimetime1.4.fbmod", "RealBroadcastMusicCBSPrimetime1.4.fbmod",
                                "M27_NFLScorebugs_CBS_v3.fbmod", "Mudded Wilson NFL BALL.fbmod"})
        self.assertFalse(any("Crowd Density" in n for n in got))                       # FULL: no crowd mod

    def test_other_mods_keep_base_state_and_order(self):
        built = mp.build_pack(BASE, mp.Choice("FOX", 3, 30.0, False))
        self.assertEqual([n for n, _ in built], [n for n, _ in BASE])
        keep = dict(BASE)
        for name in ("MUTRemover1.6.fbmod", "No VRAM Warning.fbmod", "Special Teams Formations.fbmod",
                     "Madden 27 Stadium Experience Mod (2.3).fbmod"):
            self.assertEqual(dict(built)[name], keep[name])

    def test_pack_names(self):
        self.assertEqual(mp.Choice("FOX", 2, 60.0, False).pack_name, "Mu FOX Tier2 Mudded")
        self.assertEqual(mp.Choice("TNF", "FULL", None, True).pack_name, "Mu TNF Full BCA")
        self.assertEqual(mp.Choice("FOX", 2, 60.0, False, mode="static").pack_name,
                         "Mu Static FOX Tier2 Mudded")
        self.assertEqual(mp.Choice("TNF", "FULL", None, True, mode="static").pack_name,
                         "Mu Static TNF Full BCA")

    def test_choose_passes_mode_through(self):
        g = game(week=6, game_time="Mon 8:30 PM", home_pop_pct=0.9, home_form=0.8)
        c = mp.choose(g)
        self.assertEqual(c.mode, "packs")
        self.assertTrue(c.pack_name.startswith("Mu MNF "))
        s = mp.choose(g, mode="static")
        self.assertEqual(s.mode, "static")
        self.assertTrue(s.pack_name.startswith("Mu Static MNF "))
        self.assertEqual(s.window, c.window)
        self.assertEqual((s.tier, s.score, s.bca), (c.tier, c.score, c.bca))
        with self.assertRaises(ValueError):
            mp.Choice("FOX", 2, 60.0, False, mode="bogus")

    def test_choose(self):
        c = mp.choose(game(week=6, game_time="Mon 8:30 PM", home_pop_pct=0.9, home_form=0.8))
        self.assertEqual((c.window, c.bca), ("MNF", True))

    def test_static_mode_switches_legacy_groups_off(self):
        c = mp.Choice("TNF", 1, 70.0, False, mode="static")
        for name in (
            "m27_SNF_presentation_mod_2.3.fbmod",
            "m27_MNF_Presentation_mod_2.3.fbmod",
            "m27_TNF_Presentation_mod_2.3.fbmod",
            "m27_FOX_Presentation_mod_2.3.fbmod",
            "m27_CBS_presentation_mod_2.3.1.fbmod",
            "RealBroadcastMusicFOXPrimetime1.4.fbmod",
            "RealBroadcastMusicCBSPrimetime1.4.fbmod",
            "M27_NFLScorebugs_FOX_v3.fbmod",
            "M27_NFLScorebugs_CBS_v3.fbmod",
            "Fox NFL Team Logos 1.4.fbmod",
            "Cbs NFL Team Logos 1.4.fbmod",
        ):
            self.assertIs(mp.switched(name, c), False, name)

    def test_static_mode_keeps_crowd_ball_and_unmatched_rules(self):
        c = mp.Choice("CBS", 1, 70.0, False, mode="static")
        self.assertIs(mp.switched("Dynamic Crowd Density - Tier 1 (80%).fbmod", c), True)
        self.assertIs(mp.switched("Dynamic Crowd Density - Tier 2 (70%).fbmod", c), False)
        self.assertIs(mp.switched("BCA Pink Oct.fbmod", c), False)
        self.assertIs(mp.switched("Mudded Wilson NFL BALL.fbmod", c), True)
        self.assertIs(mp.switched("Mu_Presentation.fbmod", c), None)
        self.assertIs(mp.switched("Special Teams Formations.fbmod", c), None)
        bca = mp.Choice("CBS", "FULL", None, True, mode="static")
        self.assertIs(mp.switched("BCA Pink Oct.fbmod", bca), True)
        self.assertIs(mp.switched("Mudded Wilson NFL BALL.fbmod", bca), False)
        self.assertFalse(any(mp.switched(n, bca) for n in
                             ("Dynamic Crowd Density - Tier 1 (80%).fbmod",)))

    def test_static_build_turns_legacy_off_and_keeps_static_mod_enabled(self):
        base = list(BASE) + [("Mu_Presentation.fbmod", True)]
        built = mp.build_pack(base, mp.Choice("CBS", 1, 70.0, False, mode="static"))
        self.assertEqual([n for n, _ in built], [n for n, _ in base])
        got = dict(built)
        self.assertIs(got["Mu_Presentation.fbmod"], True)
        self.assertIs(got["m27_CBS_presentation_mod_2.3.1.fbmod"], False)
        self.assertIs(got["m27_TNF_Presentation_mod_2.3.fbmod"], False)
        self.assertIs(got["RealBroadcastMusicCBSPrimetime1.4.fbmod"], False)
        self.assertIs(got["M27_NFLScorebugs_CBS_v3.fbmod"], False)
        self.assertIs(got["Cbs NFL Team Logos 1.4.fbmod"], False)
        self.assertIs(got["M27_NFLScorebugs_FOX_v3.fbmod"], False)
        self.assertIs(got["Fox NFL Team Logos 1.4.fbmod"], False)
        self.assertIs(got["Dynamic Crowd Density - Tier 1 (80%).fbmod"], True)
        self.assertIs(got["Mudded Wilson NFL BALL.fbmod"], True)
        self.assertIs(got["MUTRemover1.6.fbmod"], True)


class ConfigTest(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        with open(self.path, "w") as f:
            json.dump({"Games": {"Madden27": {"Options": {"SelectedPack": "Default"},
                                              "Packs": {"Default": "a.fbmod:True"}}}}, f)

    def tearDown(self):
        os.remove(self.path)

    def test_write_selects_and_keeps_other_packs(self):
        mp.write_pack(self.path, "Mu FOX Tier1 Mudded", [("a.fbmod", False), ("b.fbmod", True)])
        cfg = json.load(open(self.path))["Games"]["Madden27"]
        self.assertEqual(cfg["Packs"]["Default"], "a.fbmod:True")
        self.assertEqual(cfg["Packs"]["Mu FOX Tier1 Mudded"], "a.fbmod:False|b.fbmod:True")
        self.assertEqual(cfg["Options"]["SelectedPack"], "Mu FOX Tier1 Mudded")

    def test_missing_base_pack(self):
        with self.assertRaises(SystemExit):
            mp.base_pack(self.path)

    def test_seed_base_refuses_while_manager_open(self):
        with mock.patch.dict(os.environ, {"MMC_CONFIG": self.path}), \
                mock.patch.object(mp, "manager_running", return_value=True):
            with self.assertRaises(SystemExit):
                mp.main(["seed-base", "--from", "Default"])
        self.assertNotIn(mp.BASE_PACK, json.load(open(self.path))["Games"]["Madden27"]["Packs"])

    def test_seed_base_copies(self):
        with mock.patch.dict(os.environ, {"MMC_CONFIG": self.path}), \
                mock.patch.object(mp, "manager_running", return_value=False):
            mp.main(["seed-base", "--from", "Default"])
            with self.assertRaises(SystemExit):                     # never overwrites
                mp.main(["seed-base", "--from", "Default"])
        cfg = json.load(open(self.path))["Games"]["Madden27"]
        self.assertEqual(cfg["Packs"][mp.BASE_PACK], "a.fbmod:True")
        self.assertEqual(cfg["Options"]["SelectedPack"], "Default")


class _FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeConn:
    def __init__(self):
        self._cur = _FakeCursor()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self._cur


STATIC_CFG = {
    "schema_version": 1,
    "mode": "static",
    "mod": {
        "file": "Mu_Presentation.fbmod",
        "version": "1.0-b3491796",
        "game_build": 3491796,
        "header_hash": None,
        "sha256": "a" * 64,
        "acceptance_report": "reports/acceptance.md",
        "accepted_by": "JR",
        "accepted_on": "2026-12-16",
    },
    "pack_prefix": "Mu Static",
}


def _run_write(monkeypatch, tmp_path, base_entries, mode="static", games=None):
    from pipeline import presentation
    config = tmp_path / "manager_config.json"
    config.write_text(json.dumps({"Games": {"Madden27": {
        "Options": {"SelectedPack": "Default"},
        "Packs": {mp.BASE_PACK: mp.format_pack(base_entries), "Default": "x.fbmod:True"},
    }}}))
    monkeypatch.setenv("MMC_CONFIG", str(config))
    monkeypatch.setattr(presentation, "active_mode", lambda path=None: mode)
    monkeypatch.setattr(presentation, "load_config", lambda path=None: dict(STATIC_CFG, mode=mode))
    monkeypatch.setattr(mp, "connect", lambda: _FakeConn())
    monkeypatch.setattr(mp, "current_week", lambda cur: (2036, 2))
    monkeypatch.setattr(mp, "load_games", lambda *a, **k: list(games if games is not None else [game()]))
    calls = {"running": 0}
    monkeypatch.setattr(mp, "manager_running", lambda: calls.__setitem__("running", calls["running"] + 1) or False)
    return config, calls


def test_static_write_refuses_invalid_base_before_any_write(monkeypatch, tmp_path, capsys):
    base = [
        ("Mu_Presentation.fbmod", True),
        ("m27_FOX_presentation_mod_2.3.fbmod", True),          # legacy presentation left on
        ("Mudded Wilson NFL BALL.fbmod", False),
    ]
    config, calls = _run_write(monkeypatch, tmp_path, base)
    before = config.read_text()
    with pytest.raises(SystemExit) as exc:
        mp.main(["write", "--team", "PHI", "--week", "2"])
    message = str(exc.value)
    assert "static mode base pack validation failed" in message
    assert "m27_FOX_presentation_mod_2.3.fbmod" in message
    assert config.read_text() == before
    assert calls["running"] == 0


def test_static_write_refuses_missing_static_mod(monkeypatch, tmp_path):
    base = [("m27_FOX_presentation_mod_2.3.fbmod", False), ("Mudded Wilson NFL BALL.fbmod", True)]
    config, calls = _run_write(monkeypatch, tmp_path, base)
    before = config.read_text()
    with pytest.raises(SystemExit) as exc:
        mp.main(["write", "--team", "PHI", "--week", "2"])
    assert "Mu_Presentation.fbmod" in str(exc.value)
    assert config.read_text() == before
    assert calls["running"] == 0


def test_static_write_generates_mu_static_pack(monkeypatch, tmp_path):
    base = [
        ("Mu_Presentation.fbmod", True),
        ("m27_FOX_presentation_mod_2.3.fbmod", False),
        ("RealBroadcastMusicFOXPrimetime1.4.fbmod", False),
        ("M27_NFLScorebugs_FOX_v3.fbmod", False),
        ("Fox NFL Team Logos 1.4.fbmod", False),
        ("Dynamic Crowd Density - Tier 2 (70%).fbmod", True),
        ("Mudded Wilson NFL BALL.fbmod", False),
        ("BCA Pink Oct.fbmod", False),
    ]
    config, calls = _run_write(monkeypatch, tmp_path, base, mode="static",
                               games=[game(game_time="Sun 1:00 PM", away_conference="NFC")])
    mp.main(["write", "--team", "PHI", "--week", "2"])
    packs = json.loads(config.read_text())["Games"]["Madden27"]["Packs"]
    assert not any(name.startswith("Mu FOX ") for name in packs)
    new_name = "Mu Static FOX Tier2 Mudded"
    assert new_name in packs
    entries = dict(mp.parse_pack(packs[new_name]))
    assert entries["Mu_Presentation.fbmod"] is True
    assert entries["m27_FOX_presentation_mod_2.3.fbmod"] is False
    assert entries["RealBroadcastMusicFOXPrimetime1.4.fbmod"] is False
    assert entries["M27_NFLScorebugs_FOX_v3.fbmod"] is False
    assert entries["Fox NFL Team Logos 1.4.fbmod"] is False
    assert entries["Dynamic Crowd Density - Tier 2 (70%).fbmod"] is True
    assert calls["running"] == 1


def test_plan_reports_mode_and_expected_window(monkeypatch, capsys):
    from pipeline import presentation
    monkeypatch.setattr(presentation, "active_mode", lambda path=None: "static")
    monkeypatch.setattr(mp, "connect", lambda: _FakeConn())
    monkeypatch.setattr(mp, "current_week", lambda cur: (2036, 2))
    monkeypatch.setattr(mp, "load_games", lambda *a, **k: [
        game(game_time="Sun 8:20 PM", away_conference="AFC"),
        game(game_time="Sun 1:00 PM", away_conference="NFC"),
    ])
    mp.main(["plan"])
    out = capsys.readouterr().out
    assert "presentation mode: static" in out
    assert "Mu Static SNF Tier1 Mudded" in out
    assert "expected window SNF" in out
    assert "Mu Static FOX Tier2 Mudded" in out
    assert "expected window FOX" in out


def test_plan_packs_mode_reports_packs(monkeypatch, capsys):
    from pipeline import presentation
    monkeypatch.setattr(presentation, "active_mode", lambda path=None: "packs")
    monkeypatch.setattr(mp, "connect", lambda: _FakeConn())
    monkeypatch.setattr(mp, "current_week", lambda cur: (2036, 2))
    monkeypatch.setattr(mp, "load_games", lambda *a, **k: [game(game_time="Sun 8:20 PM")])
    mp.main(["plan"])
    out = capsys.readouterr().out
    assert "presentation mode: packs" in out
    assert "Mu SNF Tier1 Mudded" in out
    assert "expected window SNF" in out
    assert "Mu Static" not in out


if __name__ == "__main__":
    unittest.main()


def test_launch_runs_the_manager_from_its_own_folder(monkeypatch):
    """2026-11-12: from cwd=/mnt/c Frosty's executor failed to load the pack and no Madden window
    appeared; the same -launch from the manager's own folder applied cleanly. The manager's
    directory is the working directory the launch needs (MUSE_EMBER_EVALUATION.md §2.2)."""
    calls = []

    class Done:
        stdout = "C:\\MMC\\MMCModManager.exe"

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return Done()

    monkeypatch.setattr(mp.subprocess, "run", fake_run)
    monkeypatch.setenv("MMC_MANAGER_DIR", "/mnt/c/MMC")

    mp.launch("Mu Test")

    assert len(calls) == 2
    assert calls[1][0][-2:] == ["-launch", "Mu Test"]
    assert calls[1][1]["cwd"] == "/mnt/c/MMC"


def test_manager_running_uses_the_hidden_windows_runner(monkeypatch):
    """M-5163: the install path's tasklist.exe check must not flash a console window."""
    from tools.mmc_harness import win_hidden

    calls = []

    class Done:
        returncode = 0
        stdout = '"MMCModManager.exe","1","Console","1","1 K"\r\n'

    def fake_run(argv, **kwargs):
        calls.append((list(argv), dict(kwargs)))
        return Done()

    monkeypatch.setattr(win_hidden, "hidden_run", fake_run)
    monkeypatch.setattr(mp, "TASKLIST", "/mnt/c/Windows/System32/tasklist.exe")
    assert mp.manager_running() is True
    assert calls == [(
        ["/mnt/c/Windows/System32/tasklist.exe", "/FI", "IMAGENAME eq MMCModManager.exe",
         "/FO", "CSV", "/NH"],
        {"capture_output": True, "text": True, "timeout": 20},
    )]


def test_manager_running_fails_closed_when_tasklist_fails_or_is_empty(monkeypatch):
    """Audit-cp F6 / M-5198 F1: a failed or empty tasklist is never 'not running'."""
    from tools.mmc_harness import win_hidden

    class Proc:
        def __init__(self, returncode, stdout):
            self.returncode = returncode
            self.stdout = stdout

    cases = [
        Proc(1, ""),                              # failed command, empty stdout (audit repro r4)
        Proc(0, ""),                              # success exit but no usable output
        Proc(0, "   \r\n"),                       # whitespace-only output is still no answer
        Proc(1, '"MMCModManager.exe","1","Console","1","1 K"\r\n'),  # failed command with text
    ]
    for proc in cases:
        with monkeypatch.context() as m:
            m.setattr(win_hidden, "hidden_run", lambda *a, _p=proc, **k: _p)
            with pytest.raises(SystemExit) as exc:
                mp.manager_running()
            assert "can't check whether MMCModManager.exe is running" in str(exc.value)


def test_manager_running_accepts_csv_row_and_localized_no_match_as_not_running(monkeypatch):
    """M-5225 L1: CSV /NH output is locale-independent; any non-empty rc-0 non-match is False."""
    from tools.mmc_harness import win_hidden

    class Proc:
        def __init__(self, stdout):
            self.returncode = 0
            self.stdout = stdout

    with monkeypatch.context() as m:
        m.setattr(win_hidden, "hidden_run",
                  lambda *a, **k: Proc('"MMCModManager.exe","4321","Console","1","12,345 K"\r\n'))
        assert mp.manager_running() is True

    for text in (
        "INFO: No tasks are running which match the specified criteria.\r\n",
        "INFORMATION: Keine Aufgaben entsprechen den angegebenen Kriterien.\r\n",
        "Informations : Aucune tâche ne correspond aux critères spécifiés.\r\n",
        "garbage without header",
    ):
        with monkeypatch.context() as m:
            m.setattr(win_hidden, "hidden_run", lambda *a, _p=text, **k: Proc(_p))
            assert mp.manager_running() is False


def test_packs_mode_refuses_enabled_static_mod_in_mu_base(monkeypatch, tmp_path, capsys):
    """Audit-cp F3: a scratch config or packs fallback with Mu_Presentation.fbmod enabled in
    Mu Base is refused fail-closed instead of mixing the static and legacy presentation mods."""
    from pipeline import presentation
    cfg = {"schema_version": 1, "mode": "packs",
           "mod": {"file": "Mu_Presentation.fbmod"}}
    base = [("Mu_Presentation.fbmod", True), ("m27_FOX_presentation_mod_2.3.fbmod", True)]
    errors = presentation.validate_base_entries(base, cfg)
    assert errors and "Mu_Presentation.fbmod" in errors[0]
    assert "packs" in errors[0]
    assert presentation.validate_base_entries(
        [("Mu_Presentation.fbmod", False), ("m27_FOX_presentation_mod_2.3.fbmod", True)], cfg) == []

    config = tmp_path / "manager_config.json"
    config.write_text(json.dumps({"Games": {"Madden27": {
        "Options": {"SelectedPack": "Default"},
        "Packs": {mp.BASE_PACK: mp.format_pack(base), "Default": "x.fbmod:True"},
    }}}))
    monkeypatch.setenv("MMC_CONFIG", str(config))
    monkeypatch.setattr(presentation, "active_mode", lambda path=None: "packs")
    monkeypatch.setattr(presentation, "load_config", lambda path=None: dict(cfg))
    monkeypatch.setattr(mp, "connect", lambda: _FakeConn())
    monkeypatch.setattr(mp, "current_week", lambda cur: (2036, 2))
    monkeypatch.setattr(mp, "load_games", lambda *a, **k: [game()])
    before = config.read_text()
    with pytest.raises(SystemExit) as exc:
        mp.main(["write", "--team", "PHI", "--week", "2"])
    assert "packs mode base pack validation failed" in str(exc.value)
    assert config.read_text() == before


# ---------- the applied tree's own receipt (M-2584): ModData/<pack>/Data/mods.json ----------

def test_applied_mods_reads_mmcs_own_receipt(tmp_path):
    path = tmp_path / "Mu Test" / "Data" / "mods.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([{"name": "Mu Base", "version": "0.9", "file_name": "Mu_Base.fbmod"},
                                "not an entry"]))
    got = mp.applied_mods("Mu Test", tmp_path)
    assert got["present"] is True and got["written_ns"]
    assert Path(got["path"]) == path
    assert got["mods"] == [{"file_name": "Mu_Base.fbmod", "version": "0.9"}]


def test_applied_mods_reports_missing_unreadable_and_the_wrong_shape(tmp_path):
    got = mp.applied_mods("Mu Test", tmp_path)
    assert got["present"] is False and got["mods"] is None and "is missing" in got["why"]

    path = tmp_path / "Mu Test" / "Data" / "mods.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    got = mp.applied_mods("Mu Test", tmp_path)
    assert got["present"] is True and got["mods"] is None and "is unreadable" in got["why"]

    path.write_text(json.dumps({"mods": []}))
    got = mp.applied_mods("Mu Test", tmp_path)
    assert got["mods"] is None and "not MMC's list" in got["why"]


def test_pack_fingerprint_carries_the_packs_own_entry_list(tmp_path):
    """The applied-tree check holds this against mods.json, so the pack's own order and enabled flags
    ride on the config fingerprint; the digest itself is unchanged by the extra key."""
    config = tmp_path / "manager_config.json"
    config.write_text(json.dumps({"Games": {"Madden27": {
        "Options": {"SelectedPack": "Mu Test"},
        "Packs": {"Mu Test": "a.fbmod:True|b.fbmod:False"}}}}))
    got = mp.pack_fingerprint("Mu Test", path=str(config), mods_dir=str(tmp_path / "Mods"))
    assert got["entry_list"] == [["a.fbmod", True], ["b.fbmod", False]]
    again = mp.pack_fingerprint("Mu Test", path=str(config), mods_dir=str(tmp_path / "Mods"))
    assert got["fingerprint"] == again["fingerprint"]


def test_pack_fingerprint_carries_the_enabled_mods_mtimes(tmp_path):
    """audit-c1 F1 on M-2588: an older applied tree is MMC's reuse only when every enabled `.fbmod`
    is at or before `mods.json`, so the fingerprint carries the mtimes it already stats — enabled
    files only, `None` for a copy it could not read, and the digest unchanged (it covered them)."""
    from tools.madden_pilot import jobs
    config = tmp_path / "manager_config.json"
    config.write_text(json.dumps({"Games": {"Madden27": {
        "Options": {"SelectedPack": "Mu Test"},
        "Packs": {"Mu Test": "a.fbmod:True|b.fbmod:False"}}}}))
    nested = tmp_path / "Mods" / "Madden27"
    nested.mkdir(parents=True)
    (nested / "a.fbmod").write_bytes(b"live")
    stamp = 1_700_000_000
    os.utime(nested / "a.fbmod", (stamp, stamp))
    got = mp.pack_fingerprint("Mu Test", path=str(config), mods_dir=str(tmp_path / "Mods"))
    assert [item[0] for item in got["files"]] == ["a.fbmod"]        # the disabled mod is not stat'ed
    assert got["files"][0][2] == int(os.stat(nested / "a.fbmod").st_mtime_ns)
    assert got["files_complete"] is True and jobs._regrown_mods(got, stamp * 10**9) == ([], [])

    missing = mp.pack_fingerprint("Mu Test", path=str(config), mods_dir=str(tmp_path / "Empty"))
    assert missing["files"] == [["a.fbmod", None, None]] and missing["files_complete"] is False
    newer, unstated = jobs._regrown_mods(missing, stamp * 10**9)
    assert newer == [] and unstated == ["a.fbmod"]
    assert jobs._regrown_mods(None, 0) == (None, None)
