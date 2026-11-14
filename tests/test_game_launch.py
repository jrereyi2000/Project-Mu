"""pipeline/game_launch.py: refusals (pending moves, Madden running, no game), the pack chosen for the game and the
dry-run command, with a fake cursor and mod_packs' config / process calls patched (no database, nothing run)."""
import os
import unittest
from unittest import mock

from pipeline import game_launch as gl
from pipeline import mod_packs
from pipeline.gpu_queue import process_check

GAME = mod_packs.GameInfo(id=77, season=2036, week=5, game_time="Sun 8:20 PM", game_type="REGULAR_SEASON",
                          home="CAR", away="ATL", away_conference="NFC", division_game=True, home_pop_pct=0.9,
                          away_pop_pct=0.8, home_form=0.75)
BASE = [("m27_snf_presentation.fbmod", False), ("m27_fox_presentation.fbmod", True), ("Mudded Ball.fbmod", True),
        ("Other.fbmod", True)]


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
        # an exported MU_LAUNCH_TASK must not change the cmd.exe tests (audit-h5 F4)
        os.environ.pop("MU_LAUNCH_TASK", None)

    def test_refuses_with_pending_moves(self):
        cur = FakeCursor(pending=2)
        out = gl.launch("car", 2036, 5, cur=cur)
        self.assertEqual(set(out), {"pack", "command", "started", "refused", "game", "launch_task"})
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
        self.assertEqual(self.written, [])
        self.run_mock.assert_not_called()

    def test_env_exe_override(self):
        with mock.patch.dict("os.environ", {"MMC_MOD_MANAGER_EXE": "D:\\Tools\\MMCModManager.exe"}):
            out = gl.launch("CAR", 2036, 5, dry_run=True, cur=FakeCursor())
        self.assertIn('"D:\\Tools\\MMCModManager.exe"', out["command"])

    def test_launch_task_override_runs_the_scheduled_task(self):
        """MU_LAUNCH_TASK: the manager runs elevated from Task Scheduler, so a pack switch raises no UAC prompt.

        The task's own `-launch` pack is read back and must be the requested one; a pack that only
        the task knows would be reported as applied while another was loaded (audit-h5 F1)."""
        pack = mod_packs.choose(GAME).pack_name
        with mock.patch.dict("os.environ", {"MU_LAUNCH_TASK": "Mu Madden Research Launch"}), \
                mock.patch.object(gl, "task_xml", lambda task, run=None: (
                        f'<Exec><Command>C:\\M\\MMCModManager.exe</Command>'
                        f'<Arguments>-launch &quot;{pack}&quot;</Arguments></Exec>')):
            out = gl.launch("CAR", None, None, dry_run=True, cur=FakeCursor())
            self.assertIsNone(out["refused"])
            self.assertEqual(out["command"], f'{gl.schtasks_exe()} /run /tn "Mu Madden Research Launch"')
            self.assertEqual(out["launch_task"], {"name": "Mu Madden Research Launch", "pack": pack,
                                                  "verified": True})
            self.assertEqual(gl.command_text(gl.command("C:\\M\\MMCModManager.exe", pack)),
                             f'{gl.schtasks_exe()} /run /tn "Mu Madden Research Launch"')

    def test_launch_task_with_another_pack_is_refused(self):
        """schtasks /run cannot pass a pack: a task saved with Mu Tune cannot launch the game's pack."""
        requested = mod_packs.choose(GAME).pack_name
        with mock.patch.dict("os.environ", {"MU_LAUNCH_TASK": "Mu Madden Research Launch"}), \
                mock.patch.object(gl, "task_xml", lambda task, run=None: (
                        '<Arguments>-launch "Mu Tune"</Arguments>')):
            out = gl.launch("CAR", None, None, dry_run=True, cur=FakeCursor())
        self.assertIn("launches 'Mu Tune'", out["refused"])
        self.assertIn(repr(requested), out["refused"])
        self.assertFalse(out["started"])
        self.assertEqual(out["launch_task"], {"name": "Mu Madden Research Launch", "pack": "Mu Tune",
                                              "verified": False})
        self.run_mock.assert_not_called()

    def test_launch_task_that_cannot_be_read_is_refused(self):
        with mock.patch.dict("os.environ", {"MU_LAUNCH_TASK": "Mu Madden Research Launch"}), \
                mock.patch.object(gl, "task_xml", lambda task, run=None: ""):
            out = gl.launch("CAR", 2036, 5, cur=FakeCursor())
        self.assertIn("cannot be read", out["refused"])
        self.assertIsNone(out["launch_task"]["pack"])
        self.assertFalse(out["launch_task"]["verified"])
        self.run_mock.assert_not_called()
        self.assertEqual(self.written, [])

    def test_a_blank_launch_task_is_no_task(self):
        """"   " used to reach `schtasks /run /tn "   "` (audit-h5 F4)."""
        with mock.patch.dict("os.environ", {"MU_LAUNCH_TASK": "   "}):
            out = gl.launch("CAR", 2036, 5, dry_run=True, cur=FakeCursor())
        self.assertIsNone(out["launch_task"])
        self.assertEqual(out["command"], f'{gl.cmd_exe()} /c start "" "C:\\Madden27Modding\\MMC\\MMCModManager.exe" '
                                         f'-launch "{out["pack"]}"')

    def test_task_pack_reads_the_tasks_own_launch_argument(self):
        self.assertEqual(gl.task_pack("t", xml='<Arguments>-launch "Mu Tune"</Arguments>'), "Mu Tune")
        self.assertEqual(gl.task_pack("t", xml='<Arguments>-launch &quot;Mu Tune&quot;</Arguments>'), "Mu Tune")
        self.assertEqual(gl.task_pack("t", xml="<Arguments>nothing</Arguments>"), "")
        # schtasks /xml writes UTF-16 on the Windows side. The suite guard keeps the real query out
        # of tests, so this reaches the unguarded decoder (kept on the guard's `__wrapped__`).
        import subprocess
        decode = gl.task_xml.__wrapped__
        res = subprocess.CompletedProcess([], 0, stdout=(
            '<Arguments>-launch "Mu SNF Full BCA"</Arguments>').encode("utf-16-le"), stderr=b"")
        text = decode("t", run=lambda *a, **k: res)
        self.assertIn('-launch "Mu SNF Full BCA"', text)
        self.assertEqual(gl.task_pack("t", xml=text), "Mu SNF Full BCA")
        failed = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"no task")
        self.assertEqual(decode("t", run=lambda *a, **k: failed), "")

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

    def test_windows_path(self):
        self.assertEqual(gl.windows_path("/mnt/c/A B/x.exe"), "C:\\A B\\x.exe")
        self.assertEqual(gl.windows_path("C:\\x.exe"), "C:\\x.exe")

    def test_cli_help(self):
        with self.assertRaises(SystemExit) as e:
            gl.main(["--help"])
        self.assertEqual(e.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
