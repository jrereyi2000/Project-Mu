"""pipeline/game_launch.py: refusals (pending moves, Madden running, no game), the pack chosen for the game and the
dry-run command, with a fake cursor and mod_packs' config / process calls patched (no database, nothing run)."""
import hashlib
import os
import shutil
import tempfile
import unittest
from contextlib import ExitStack
from unittest import mock

from pipeline import game_launch as gl
from pipeline import mod_packs
from pipeline import presentation
from pipeline.gpu_queue import process_check

GAME = mod_packs.GameInfo(id=77, season=2036, week=5, game_time="Sun 8:20 PM", game_type="REGULAR_SEASON",
                          home="CAR", away="ATL", away_conference="NFC", division_game=True, home_pop_pct=0.9,
                          away_pop_pct=0.8, home_form=0.75)
BASE = [("m27_snf_presentation.fbmod", False), ("m27_fox_presentation.fbmod", True), ("Mudded Ball.fbmod", True),
        ("Other.fbmod", True)]

MOD_BYTES = b"owned presentation mod bytes"
MOD_SHA = hashlib.sha256(MOD_BYTES).hexdigest()
STATIC_CFG = {
    "schema_version": 1,
    "mode": "static",
    "mod": {
        "file": "Mu_Presentation.fbmod",
        "version": "1.0-b3491796",
        "game_build": 3491796,
        "header_hash": None,
        "sha256": MOD_SHA,
        "acceptance_report": "reports/acceptance.md",
        "accepted_by": "JR",
        "accepted_on": "2026-12-16",
    },
    "pack_prefix": "Mu Static",
}
# Legacy presentation/music/scorebug/logo entries are on in this base so the static pack proves
# build_pack switches them off; crowd and ball entries stay governed by their usual rules.
STATIC_BASE = [
    ("Mu_Presentation.fbmod", True),
    ("m27_fox_presentation.fbmod", True),
    ("RealBroadcastMusicFOXPrimetime1.4.fbmod", True),
    ("M27_NFLScorebugs_FOX_v3.fbmod", True),
    ("Fox NFL Team Logos 1.4.fbmod", True),
    ("Dynamic Crowd Density - Tier 2 (70%).fbmod", True),
    ("BCA Pink Oct.fbmod", False),
    ("Mudded Wilson NFL BALL.fbmod", True),
    ("Other.fbmod", True),
]


class FakeCursor:
    def __init__(self, pending=0):
        self.pending = pending
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return (self.pending,)


class LaunchTest(unittest.TestCase):
    def setUp(self):
        self.games = [GAME]
        self.loaded = []

        def load_games(cur, season, week=None, team=None, game_id=None):
            self.loaded.append((season, week, team))
            return list(self.games)

        self.written = []
        patches = [
            mock.patch.object(mod_packs, "load_games", load_games),
            mock.patch.object(mod_packs, "current_week", lambda cur: (2036, 5)),
            mock.patch.object(mod_packs, "config_path", lambda: "/mnt/c/fake/manager_config.json"),
            mock.patch.object(mod_packs, "base_pack", lambda path: list(BASE)),
            mock.patch.object(mod_packs, "manager_running", lambda: False),
            mock.patch.object(mod_packs, "write_pack", lambda *a, **k: self.written.append(a)),
            mock.patch.object(gl.subprocess, "run"),
            mock.patch.dict("os.environ", {"MMC_MANAGER_DIR": "/mnt/c/Madden27Modding/MMC"}, clear=False),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.run_mock = gl.subprocess.run
        process_check.set_process_check_mock(lambda: False)
        self.addCleanup(process_check.set_process_check_mock, None)
        os.environ.pop("MMC_MOD_MANAGER_EXE", None)

    def static_manager(self, mod_bytes=MOD_BYTES, present=True):
        manager = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, manager, True)
        mods = os.path.join(manager, "Mods", "Madden27")
        os.makedirs(mods, exist_ok=True)
        if present:
            with open(os.path.join(mods, "Mu_Presentation.fbmod"), "wb") as fh:
                fh.write(mod_bytes)
        return manager

    def static_patches(self, manager, cfg=None, base=None):
        cfg = STATIC_CFG if cfg is None else cfg
        base = STATIC_BASE if base is None else base
        return (
            mock.patch.object(presentation, "active_mode", lambda: "static"),
            mock.patch.object(presentation, "load_config", lambda: cfg),
            mock.patch.object(gl, "mod_packs_dir", lambda: manager),
            mock.patch.object(mod_packs, "base_pack", lambda path: list(base)),
        )

    def test_refuses_with_pending_moves(self):
        cur = FakeCursor(pending=2)
        out = gl.launch("car", 2036, 5, cur=cur)
        self.assertEqual(set(out), {"pack", "command", "started", "refused", "game", "presentation"})
        self.assertIsNone(out["presentation"])
        self.assertFalse(out["started"])
        self.assertIn("2 pending moves", out["refused"])
        self.assertIn("franchise_pending_moves", cur.executed[0][0])
        self.assertEqual(cur.executed[0][1], ("CAR",))
        self.assertEqual(self.loaded, [])
        self.run_mock.assert_not_called()

    def test_refuses_while_madden_runs(self):
        with process_check.mock_process_running(True):
            out = gl.launch("CAR", 2036, 5, cur=FakeCursor())
        self.assertEqual(out["refused"], "Madden 27 is already running")
        self.assertIsNone(out["pack"])
        self.run_mock.assert_not_called()

    def test_dry_run_builds_command_for_the_games_pack(self):
        out = gl.launch("CAR", None, None, dry_run=True, cur=FakeCursor())
        self.assertIsNone(out["refused"])
        self.assertFalse(out["started"])
        self.assertEqual(self.loaded, [(2036, 5, "CAR")])        # league_state's week
        self.assertEqual(out["pack"], mod_packs.choose(GAME).pack_name)
        self.assertTrue(out["pack"].startswith("Mu SNF"))        # Sunday 8:20 PM = SNF
        self.assertEqual(out["command"], f'{gl.cmd_exe()} /c start "" "C:\\Madden27Modding\\MMC\\MMCModManager.exe" '
                                         f'-launch "{out["pack"]}"')
        self.assertEqual(out["game"]["id"], 77)
        self.assertEqual(out["presentation"], {"mode": "packs", "expected_window": "SNF", "mod": None})
        self.assertEqual(self.written, [])
        self.run_mock.assert_not_called()

    def test_env_exe_override(self):
        with mock.patch.dict("os.environ", {"MMC_MOD_MANAGER_EXE": "D:\\Tools\\MMCModManager.exe"}):
            out = gl.launch("CAR", 2036, 5, dry_run=True, cur=FakeCursor())
        self.assertIn('"D:\\Tools\\MMCModManager.exe"', out["command"])

    def test_a_retired_launch_task_is_not_a_route(self):
        """audit-h5 F1, JR 2026-11-13: MU_LAUNCH_TASK is retired, so it cannot change the launch.

        On the parent (`12c976b1`) this same call returned `schtasks /run /tn …` after reading the
        task's XML, and a blank value still had its own branch; a set or blank value now leaves the
        plain cmd.exe command for the game's own pack."""
        pack = mod_packs.choose(GAME).pack_name
        for value in ("Mu Madden Research Launch", "   "):
            with mock.patch.dict("os.environ", {"MU_LAUNCH_TASK": value}):
                out = gl.launch("CAR", None, None, dry_run=True, cur=FakeCursor())
            self.assertIsNone(out["refused"])
            self.assertEqual(out["command"],
                             f'{gl.cmd_exe()} /c start "" "C:\\Madden27Modding\\MMC\\MMCModManager.exe" '
                             f'-launch "{pack}"')
            self.assertNotIn("schtasks", out["command"])
            self.assertNotIn("launch_task", out)
            self.assertEqual(gl.command("C:\\M\\MMCModManager.exe", pack)[1:3], ["/c", "start"])

    def test_the_launch_task_machinery_is_gone(self):
        """Nothing can read MU_LAUNCH_TASK or query a task's XML any more (audit-h5 F1)."""
        for name in ("launch_task", "task_xml", "task_pack", "task_provenance", "task_record",
                     "TaskPackError", "schtasks_exe"):
            self.assertFalse(hasattr(gl, name), name)

    def test_real_launch_writes_pack_and_starts(self):
        out = gl.launch("CAR", 2036, 5, cur=FakeCursor())
        self.assertTrue(out["started"])
        path, name, entries = self.written[0]
        self.assertEqual(name, out["pack"])
        self.assertIn(("m27_snf_presentation.fbmod", True), entries)
        self.assertIn(("m27_fox_presentation.fbmod", False), entries)
        argv = self.run_mock.call_args[0][0]
        self.assertTrue(argv[0].endswith("cmd.exe"))     # resolved: PATH may not hold it (M-1331)
        self.assertEqual(argv[1:], ["/c", "start", "", "C:\\Madden27Modding\\MMC\\MMCModManager.exe",
                                    "-launch", out["pack"]])
        # the manager runs from its own folder: from anywhere else Frosty fails to load the pack
        # and the game never starts (2026-11-12, MUSE_EMBER_EVALUATION.md §2.2)
        self.assertEqual(self.run_mock.call_args[1]["cwd"], "/mnt/c/Madden27Modding/MMC")

    def test_mod_packs_dir_converts_a_windows_exe_path(self):
        self.assertEqual(gl.mod_packs_dir(), "/mnt/c/Madden27Modding/MMC")
        with mock.patch.dict(os.environ, {"MMC_MOD_MANAGER_EXE": "D:\\Tools\\MMCModManager.exe"}):
            self.assertEqual(gl.mod_packs_dir(), "/mnt/d/Tools")
        with mock.patch.dict(os.environ, {"MMC_MOD_MANAGER_EXE": "/mnt/e/Other/MMCModManager.exe"}):
            self.assertEqual(gl.mod_packs_dir(), "/mnt/e/Other")

    def test_refuses_while_manager_open(self):
        with mock.patch.object(mod_packs, "manager_running", lambda: True):
            out = gl.launch("CAR", 2036, 5, cur=FakeCursor())
        self.assertIn("MMCModManager.exe is open", out["refused"])
        self.assertEqual(self.written, [])
        self.run_mock.assert_not_called()

    def test_refuses_without_one_game(self):
        self.games = []
        out = gl.launch("CAR", 2036, 9, dry_run=True, cur=FakeCursor())
        self.assertIn("0 games", out["refused"])

    def test_missing_config_refuses(self):
        def no_config():
            raise SystemExit("set MMC_CONFIG: found 0 manager_config.json files")
        with mock.patch.object(mod_packs, "config_path", no_config):
            out = gl.launch("CAR", 2036, 5, dry_run=True, cur=FakeCursor())
        self.assertIn("MMC_CONFIG", out["refused"])
        self.assertIsNotNone(out["pack"])

    def test_static_launch_requires_clean_raw_base_and_writes_mu_static_pack(self):
        manager = self.static_manager()
        # Audit-cp F9: raw Mu Base is validated before building the pack, so legacy groups must
        # already be off in the base; static mode's pack builder keeps them off and preserves the
        # static mod, crowd and ball rules.
        clean_base = [
            (n, False if n in ("m27_fox_presentation.fbmod",
                               "RealBroadcastMusicFOXPrimetime1.4.fbmod",
                               "M27_NFLScorebugs_FOX_v3.fbmod",
                               "Fox NFL Team Logos 1.4.fbmod") else e)
            for n, e in STATIC_BASE
        ]
        with ExitStack() as stack:
            for p in self.static_patches(manager, base=clean_base):
                stack.enter_context(p)
            out = gl.launch("CAR", 2036, 5, cur=FakeCursor())
        self.assertIsNone(out["refused"])
        self.assertTrue(out["started"])
        self.assertTrue(out["pack"].startswith("Mu Static SNF "))
        self.assertEqual(out["presentation"],
                         {"mode": "static", "expected_window": "SNF", "mod": "Mu_Presentation.fbmod"})
        self.assertEqual(len(self.written), 1)
        _, name, entries = self.written[0]
        self.assertEqual(name, out["pack"])
        buildt = dict(entries)
        self.assertTrue(buildt["Mu_Presentation.fbmod"])
        for legacy in ("m27_fox_presentation.fbmod", "RealBroadcastMusicFOXPrimetime1.4.fbmod",
                       "M27_NFLScorebugs_FOX_v3.fbmod", "Fox NFL Team Logos 1.4.fbmod"):
            self.assertFalse(buildt[legacy], legacy)
        # crowd, ball and unmatched entries follow the same rules as packs mode
        packs_built = dict(mod_packs.build_pack(clean_base, mod_packs.choose(GAME)))
        for name in ("Dynamic Crowd Density - Tier 2 (70%).fbmod", "BCA Pink Oct.fbmod",
                     "Mudded Wilson NFL BALL.fbmod", "Other.fbmod"):
            self.assertEqual(buildt[name], packs_built[name], name)
        self.run_mock.assert_called_once()

    def test_static_launch_refuses_raw_base_with_legacy_enabled(self):
        manager = self.static_manager()
        with ExitStack() as stack:
            for p in self.static_patches(manager):
                stack.enter_context(p)
            out = gl.launch("CAR", 2036, 5, dry_run=True, cur=FakeCursor())
        self.assertFalse(out["started"])
        self.assertTrue(out["refused"].startswith("presentation:"))
        self.assertIn("m27_fox_presentation.fbmod", out["refused"])
        self.assertEqual(self.written, [])
        self.run_mock.assert_not_called()

    def test_packs_launch_refuses_enabled_static_mod_in_base(self):
        manager = self.static_manager()
        base = [("Mu_Presentation.fbmod", True), ("m27_fox_presentation.fbmod", True),
                ("Mudded Ball.fbmod", True)]
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(presentation, "active_mode", lambda: "packs"))
            stack.enter_context(mock.patch.object(
                presentation, "load_config",
                lambda path=None: {"schema_version": 1, "mode": "packs",
                                   "mod": {"file": "Mu_Presentation.fbmod"}}))
            stack.enter_context(mock.patch.object(gl, "mod_packs_dir", lambda: manager))
            stack.enter_context(mock.patch.object(mod_packs, "base_pack", lambda path: list(base)))
            out = gl.launch("CAR", 2036, 5, dry_run=True, cur=FakeCursor())
        self.assertFalse(out["started"])
        self.assertTrue(out["refused"].startswith("presentation:"))
        self.assertIn("Mu_Presentation.fbmod", out["refused"])
        self.assertEqual(self.written, [])
        self.run_mock.assert_not_called()

    def test_static_refuses_without_static_mod_before_write_or_launch(self):
        manager = self.static_manager()
        base = [e for e in STATIC_BASE if e[0] != "Mu_Presentation.fbmod"]
        with ExitStack() as stack:
            for p in self.static_patches(manager, base=base):
                stack.enter_context(p)
            out = gl.launch("CAR", 2036, 5, cur=FakeCursor())
        self.assertFalse(out["started"])
        self.assertTrue(out["refused"].startswith("presentation:"))
        self.assertIn("Mu_Presentation.fbmod", out["refused"])
        self.assertEqual(self.written, [])
        self.run_mock.assert_not_called()

    def test_static_refuses_when_built_entries_have_legacy_enabled(self):
        manager = self.static_manager()
        with ExitStack() as stack:
            for p in self.static_patches(manager):
                stack.enter_context(p)
            stack.enter_context(mock.patch.object(mod_packs, "build_pack", lambda base, choice: list(base)))
            out = gl.launch("CAR", 2036, 5, cur=FakeCursor())
        self.assertFalse(out["started"])
        self.assertTrue(out["refused"].startswith("presentation:"))
        self.assertIn("m27_fox_presentation.fbmod", out["refused"])
        self.assertEqual(self.written, [])
        self.run_mock.assert_not_called()

    def test_static_refuses_on_mod_sha_mismatch_or_missing(self):
        cases = [
            ("mismatch", {"mod_bytes": b"wrong bytes"}, "SHA-256 mismatch"),
            ("missing", {"present": False}, "not found"),
        ]
        for label, kwargs, expected in cases:
            with self.subTest(label):
                manager = self.static_manager(**kwargs)
                with ExitStack() as stack:
                    for p in self.static_patches(manager):
                        stack.enter_context(p)
                    out = gl.launch("CAR", 2036, 5, dry_run=True, cur=FakeCursor())
                self.assertFalse(out["started"])
                self.assertTrue(out["refused"].startswith("presentation:"))
                self.assertIn(expected, out["refused"])
                self.assertEqual(self.written, [])
                self.run_mock.assert_not_called()

    def test_static_dry_run_validates_and_reports_refusal(self):
        manager = self.static_manager()
        base = [e for e in STATIC_BASE if e[0] != "Mu_Presentation.fbmod"]
        with ExitStack() as stack:
            for p in self.static_patches(manager, base=base):
                stack.enter_context(p)
            out = gl.launch("CAR", 2036, 5, dry_run=True, cur=FakeCursor())
        self.assertFalse(out["started"])
        self.assertTrue(out["refused"].startswith("presentation:"))
        self.assertIn("Mu_Presentation.fbmod", out["refused"])
        self.assertEqual(self.written, [])
        self.run_mock.assert_not_called()

    def test_invalid_presentation_config_refuses_on_dry_run_and_real(self):
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run), \
                 mock.patch.object(presentation, "active_mode",
                                   side_effect=presentation.PresentationConfigError("bad config")):
                out = gl.launch("CAR", 2036, 5, dry_run=dry_run, cur=FakeCursor())
            self.assertFalse(out["started"])
            self.assertEqual(out["refused"], "presentation: bad config")
            self.assertEqual(self.written, [])
            self.run_mock.assert_not_called()

    def test_windows_path(self):
        self.assertEqual(gl.windows_path("/mnt/c/A B/x.exe"), "C:\\A B\\x.exe")
        self.assertEqual(gl.windows_path("C:\\x.exe"), "C:\\x.exe")

    def test_cli_help(self):
        with self.assertRaises(SystemExit) as e:
            gl.main(["--help"])
        self.assertEqual(e.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
