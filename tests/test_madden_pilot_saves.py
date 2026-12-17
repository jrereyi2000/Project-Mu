"""Parking the saves folder for a boot-game run (MADDEN_PILOT.md §5.1, JR 2026-11-13).

`boot-game --park-saves` moves every save but the target (and its autosave) into the sibling
`Mu Saves Parked/<timestamp>/`, so CURRENT FRANCHISES has one save to load, and restores them in a
`finally`; `restore-saves` is the crash-recovery half. Every test uses a temp saves tree: no PC, no
Madden, no real save and no real `Mu Saves Parked/` folder is touched.

The audit's findings on `7de55102` (M-1164) are pinned here too: a real CURRENT FRANCHISES frame's
footer and create button are not tiles (F1), every saves-folder job — `launch` included — recovers a
stale park first (F2), a part-way park that could not move every file back stays visible to
`restore-saves` and a failed restore names the file that actually failed (F3), `recover_park` logs
through its caller's log (F4), `restore-saves` is registered in `JOBS` (F5) and the hand-back file
carries the park's outcome (F6).
"""
import datetime
import json
import os
from pathlib import Path

import pytest

import pipeline.notify
from tools.madden_pilot import __main__ as cli
from tools.madden_pilot import jobs
from tools.madden_pilot.__main__ import ScriptedMadden
from tools.madden_pilot.navigate import Pilot
from tools.madden_pilot.screens import Frame, load_catalog

CAT = load_catalog()
TARGET = "CAREER-TUNE-X"
FIXTURES = Path(__file__).parent / "fixtures" / "visual_mod_check"


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


@pytest.fixture(autouse=True)
def no_real_watcher(monkeypatch):
    def boom():
        raise AssertionError("tests must not run the real watcher check")
    monkeypatch.setattr(jobs, "watcher_running", boom)


def saves_tree(tmp_path):
    """A fake saves folder: three clones, their autosaves and two save classes that must not move."""
    folder = tmp_path / "saves"
    folder.mkdir(parents=True)
    for name, body in (("CAREER-TUNE-X", b"x-save"), ("CAREER-TUNE-X-AUTOSAVE", b"x-auto"),
                       ("CAREER-TUNE-P4A", b"p4a-save"), ("CAREER-TUNE-P4A-AUTOSAVE", b"p4a-auto"),
                       ("CAREER-MU2026", b"mu-save"), ("CAREER-2029SB", b"real-save"),
                       ("desktop.ini", b"[.ShellClassInfo]")):
        (folder / name).write_bytes(body)
    return folder


def names(folder):
    return sorted(p.name for p in Path(folder).iterdir())


def fake_madden(start="FRANCHISE_LIST", tiles=("TUNE-X",), **kw):
    log = []
    return ScriptedMadden(CAT, start=start, tiles=tiles, out=log.append, **kw), log


def make_pilot(tmp_path, fake):
    return Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight)


def boot(tmp_path, fake, folder, **kw):
    kw.setdefault("save", TARGET)
    kw.setdefault("watcher", lambda: False)
    kw.setdefault("launch", False)
    kw.setdefault("folder", folder)
    return jobs.boot_game(make_pilot(tmp_path, fake), **kw)


# ------------------------------------------------------------------ park / restore round trip
def test_park_moves_every_other_save_and_keeps_the_target_and_its_autosave(tmp_path):
    folder = saves_tree(tmp_path)
    sizes = {p.name: p.stat().st_size for p in folder.iterdir()}
    out = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)

    assert out["ok"] and out["verified"], out
    assert names(folder) == ["CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE", "desktop.ini"]
    assert out["counts"] == {"before": 7, "after": 3}
    # the park is the saves folder's sibling, one timestamped folder per run
    park = Path(out["park_dir"])
    assert park.parent == tmp_path / jobs.PARK_DIRNAME
    assert names(park) == sorted(["CAREER-TUNE-P4A", "CAREER-TUNE-P4A-AUTOSAVE", "CAREER-MU2026",
                                  "CAREER-2029SB", jobs.PARK_MANIFEST])
    # the manifest says what moved, how big it was, when, and which save the run targets
    manifest = json.loads((park / jobs.PARK_MANIFEST).read_text())
    assert manifest["target"] == TARGET
    assert manifest["target_autosave"] == f"{TARGET}-AUTOSAVE"
    assert manifest["state"] == "parked" and manifest["verified"] is True
    assert sorted(e["name"] for e in manifest["entries"]) == out["moved"]
    for entry in manifest["entries"]:
        assert entry["size"] == sizes[entry["name"]] and entry["mtime"] > 0 and entry["mtime_iso"]
    assert not (park / jobs.PARK_RESTORED).exists()
    assert jobs.unrestored_park(folder) == park


def test_park_on_a_folder_that_already_holds_only_the_target_does_nothing(tmp_path):
    folder = tmp_path / "saves"
    folder.mkdir()
    (folder / TARGET).write_bytes(b"x")
    (folder / f"{TARGET}-AUTOSAVE").write_bytes(b"y")
    out = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    assert out["ok"] and out["moved"] == [] and out["park_dir"] is None
    assert not (tmp_path / jobs.PARK_DIRNAME).exists()          # nothing to park, no empty folder
    assert jobs.unrestored_park(folder) is None


def test_restore_puts_every_file_back_byte_for_byte_and_marks_the_park_done(tmp_path):
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    out = jobs.restore_saves(folder=folder, watch=lambda: False)          # the newest unrestored park

    assert out["ok"], out
    assert out["park_dir"] == parked["park_dir"]
    assert sorted(out["restored"]) == sorted(parked["moved"])
    assert out["counts"] == {"before": 7, "after": 7} and out["verified"]
    assert names(folder) == sorted(bodies)
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == bodies
    marker = json.loads((Path(parked["park_dir"]) / jobs.PARK_RESTORED).read_text())
    assert sorted(marker["restored"]) == sorted(parked["moved"]) and marker["verified"] is True
    assert jobs.unrestored_park(folder) is None
    # a second restore is a no-op, and a clean folder has nothing to do at all
    assert jobs.restore_saves(folder=folder, watch=lambda: False)["restored"] == []
    assert jobs.restore_saves(folder=folder, watch=lambda: False)["park_dir"] is None


def test_a_crash_leaves_the_manifest_and_restore_walks_it_back(tmp_path):
    """The crash path: the process died after parking (no marker), so the next run restores first."""
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    assert jobs.unrestored_park(folder) == Path(parked["park_dir"])     # exactly what a crash leaves

    info, why = jobs.recover_park(folder, watch=lambda: False)
    assert why is None and info["ok"], (info, why)
    assert sorted(info["restored"]) == sorted(parked["moved"])
    assert names(folder) == sorted(bodies)
    assert jobs.unrestored_park(folder) is None
    # the second start-up is silent: a clean folder is a no-op with no line
    lines = []
    assert jobs.recover_park(folder, watch=lambda: False, log=lines.append) == ({}, None)
    assert lines == []


def test_restore_refuses_a_conflict_before_moving_anything(tmp_path):
    folder = saves_tree(tmp_path)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    (folder / "CAREER-2029SB").write_bytes(b"a newer file with the same name")   # a conflict

    out = jobs.restore_saves(park_dir=parked["park_dir"], folder=folder, watch=lambda: False)
    assert not out["ok"] and out["conflicts"] == ["CAREER-2029SB"]
    assert "not overwriting" in out["why"] and jobs.RESTORE_CMD in out["why"]
    assert (folder / "CAREER-2029SB").read_bytes() == b"a newer file with the same name"
    assert (Path(parked["park_dir"]) / "CAREER-2029SB").is_file()      # still parked: no half restore
    assert not (Path(parked["park_dir"]) / jobs.PARK_RESTORED).exists()


def test_a_missing_parked_file_refuses_and_names_the_restore_command(tmp_path):
    folder = saves_tree(tmp_path)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    (Path(parked["park_dir"]) / "CAREER-MU2026").unlink()

    out = jobs.restore_saves(folder=folder, watch=lambda: False)
    assert not out["ok"] and out["missing"] == ["CAREER-MU2026"]
    assert "not guessing" in out["why"] and jobs.RESTORE_CMD in out["why"]
    assert jobs.unrestored_park(folder) == Path(parked["park_dir"])     # still owed, still visible


def test_park_refuses_a_second_park_over_an_unrestored_one(tmp_path):
    folder = saves_tree(tmp_path)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    out = jobs.park_saves("CAREER-TUNE-P4A", folder=folder, watch=lambda: False)
    assert not out["ok"] and "unrestored" in out["why"] and jobs.RESTORE_CMD in out["why"]
    assert out["park_dir"] == parked["park_dir"]
    assert names(folder) == ["CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE", "desktop.ini"]   # nothing else moved


# ------------------------------------------------------------------ the guards
@pytest.mark.parametrize("save,managed", [("CAREER-2029SB", False), ("CAREER-MU2026", False),
                                          ("CAREER-MUBASE", True), (None, False)])
def test_park_refuses_a_target_the_save_rule_refuses(tmp_path, save, managed):
    folder = saves_tree(tmp_path)
    (folder / "CAREER-MUBASE").write_bytes(b"baseline")
    out = jobs.park_saves(save, managed=managed, folder=folder, watch=lambda: False)
    assert not out["ok"]
    assert names(folder) == sorted(["CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE", "CAREER-TUNE-P4A",
                                    "CAREER-TUNE-P4A-AUTOSAVE", "CAREER-MU2026", "CAREER-2029SB",
                                    "desktop.ini", "CAREER-MUBASE"])
    assert jobs.unrestored_park(folder) is None


def test_park_and_restore_refuse_while_the_watcher_runs(tmp_path):
    folder = saves_tree(tmp_path)
    out = jobs.park_saves(TARGET, folder=folder, watch=lambda: True)
    assert not out["ok"] and "pipeline.watch_save" in out["why"] and "parked state" in out["why"]
    assert len(names(folder)) == 7

    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    back = jobs.restore_saves(park_dir=parked["park_dir"], folder=folder, watch=lambda: True)
    assert not back["ok"] and "pipeline.watch_save" in back["why"]
    assert names(folder) == ["CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE", "desktop.ini"]      # still parked


def test_park_refuses_a_missing_target_and_a_missing_folder(tmp_path):
    folder = saves_tree(tmp_path)
    assert not jobs.park_saves("CAREER-TUNE-NOPE", folder=folder, watch=lambda: False)["ok"]
    assert not jobs.park_saves(TARGET, folder=tmp_path / "nope", watch=lambda: False)["ok"]
    assert len(names(folder)) == 7


def test_a_locked_file_part_way_reverses_the_move_and_names_it(tmp_path, monkeypatch):
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}
    real_rename = os.rename

    def rename(src, dst):
        if Path(src).name == "CAREER-2029SB":
            raise PermissionError(13, "The process cannot access the file", str(src))
        return real_rename(src, dst)

    monkeypatch.setattr(jobs.os, "rename", rename)
    out = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    monkeypatch.undo()

    assert not out["ok"] and "CAREER-2029SB" in out["why"]
    assert names(folder) == sorted(bodies)                          # everything moved back
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == bodies
    assert out["stuck"] == []
    park = Path(out["park_dir"])
    manifest = json.loads((park / jobs.PARK_MANIFEST).read_text())
    assert manifest["state"] == "reversed" and manifest["failed"] == "CAREER-2029SB"
    assert (park / jobs.PARK_RESTORED).is_file()                    # finished: never blocks a retry
    assert jobs.unrestored_park(folder) is None


def test_two_parks_in_the_same_second_get_their_own_folder(tmp_path, monkeypatch):
    class Frozen(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 13, 5, 0, 0)

    monkeypatch.setattr(jobs.datetime, "datetime", Frozen)
    folder = saves_tree(tmp_path)
    first = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    jobs.restore_saves(park_dir=first["park_dir"], folder=folder, watch=lambda: False)
    second = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    assert Path(first["park_dir"]).name == "2026-11-13_050000"
    assert Path(second["park_dir"]).name == "2026-11-13_050000-2"     # never overwrites the first
    assert (Path(first["park_dir"]) / jobs.PARK_RESTORED).is_file()   # the first is finished
    assert (Path(second["park_dir"]) / "CAREER-2029SB").is_file()


def test_a_dry_run_names_what_it_would_park_and_moves_nothing(tmp_path):
    folder = saves_tree(tmp_path)
    out = jobs.park_saves(TARGET, folder=folder, watch=lambda: False, dry_run=True)
    assert out["ok"] and out["dry_run"] and out["park_dir"] is None
    assert sorted(out["moved"]) == sorted(["CAREER-TUNE-P4A", "CAREER-TUNE-P4A-AUTOSAVE",
                                           "CAREER-MU2026", "CAREER-2029SB"])
    assert len(names(folder)) == 7 and not (tmp_path / jobs.PARK_DIRNAME).exists()


# ------------------------------------------------------------------ boot-game with one save
def test_boot_game_with_the_park_on_reads_the_one_tile_and_restores_it(tmp_path, notices, monkeypatch):
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(tiles=("TUNE-X-AUTOSAVE", "TUNE-X"))     # the autosave lists first
    out = boot(tmp_path / "run", fake, folder, park=True)

    assert out["status"] == "ok", out
    assert out["screen"] == "GAME_PREGAME_READY"
    checks = [c["check"] for c in out["screen_checks"]]
    assert checks == ["park", "load", "game-week", "gameday", "pregame"]
    assert out["screen_checks"][0]["moved"] == 4
    assert out["screen_checks"][1]["solo"] is True                 # read, not searched
    # the one press is the step off the autosave tile; no sweep of the list
    list_arrows = [k["name"] for k in fake.key_log
                   if k["screen"] == "FRANCHISE_LIST" and k["name"] in ("left", "right")]
    assert list_arrows in ([], ["right"])
    # and the saves are all back by the time the job returns
    assert names(folder) == sorted(bodies)
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == bodies
    park = Path(out["screen_checks"][0]["park_dir"])
    assert (park / jobs.PARK_RESTORED).is_file()
    assert out["park"]["restore"]["verified"] is True
    assert sorted(out["park"]["restore"]["restored"]) == sorted(out["park"]["moved"])
    record = json.loads((tmp_path / "run" / "park.json").read_text())
    assert record["park_dir"] == str(park) and record["restore"]["ok"] is True
    assert jobs.unrestored_park(folder) is None


def test_sole_tile_load_falls_back_to_the_walk_when_the_list_shows_another_tile(tmp_path):
    folder = tmp_path / "saves"
    folder.mkdir()
    (folder / TARGET).write_bytes(b"x")
    fake, _ = fake_madden(tiles=("TUNE-X", "TUNE-OLD"))          # a stale tile the park didn't leave
    pilot = make_pilot(tmp_path, fake)
    pilot.look()
    assert jobs._sole_tile_load(pilot, "TUNE-X", folder) is None
    # and with only the target left behind, the same frame is read as solo
    fake, _ = fake_madden(tiles=("TUNE-X",))
    pilot = make_pilot(tmp_path, fake)
    pilot.look()
    assert jobs._sole_tile_load(pilot, "TUNE-X", folder) is True


def test_sole_tile_load_falls_back_when_another_save_is_back_on_disk(tmp_path):
    folder = saves_tree(tmp_path)
    fake, _ = fake_madden(tiles=("TUNE-X",))
    pilot = make_pilot(tmp_path, fake)
    pilot.look()
    assert jobs._sole_tile_load(pilot, "TUNE-X", folder) is None


def test_boot_game_restores_the_park_on_a_hand_back(tmp_path, notices, monkeypatch):
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}

    class UnseenMadden(ScriptedMadden):
        """PLAY SEASON GAME lands on a frame the catalog cannot name: the designed hand-back."""

        def on_key(self, name):
            if self.screen == "HUB_GAMEDAY" and name == self.keymap.get("select", "space"):
                self.screen = "SECRET_SCREEN"
                return
            super().on_key(name)

    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake = UnseenMadden(CAT, tiles=("TUNE-X",), week=1, out=lambda s: None)
    out = boot(tmp_path / "run", fake, folder, park=True)

    assert out["status"] == "handback" and out["kind"] == "Unknown", out
    assert names(folder) == sorted(bodies)                        # every save is back
    assert jobs.unrestored_park(folder) is None
    record = json.loads((tmp_path / "run" / "park.json").read_text())
    assert record["restore"]["ok"] is True and len(record["restore"]["restored"]) == 4


def test_boot_game_restores_the_park_on_a_forbidden_stop(tmp_path, notices, monkeypatch):
    from tools.madden_pilot.navigate import Forbidden

    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}

    def boom(*args, **kw):
        raise Forbidden("synthetic safety stop after the park")

    monkeypatch.setattr(jobs, "_start_madden", boom)
    fake, _ = fake_madden()
    out = boot(tmp_path / "run", fake, folder, park=True, launch=True, run=lambda argv: None,
               madden_running=lambda: False, manager_running=lambda: False)

    assert out["status"] == "stopped" and out["kind"] == "Forbidden", out
    assert names(folder) == sorted(bodies)
    record = json.loads((tmp_path / "run" / "park.json").read_text())
    assert record["restore"]["ok"] is True


def test_boot_game_restores_a_previous_park_and_then_parks_again(tmp_path, notices, monkeypatch):
    """M-1098: a park an earlier run left behind is restored first, then this run parks its own."""
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}
    stale = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)   # an earlier run died
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(tiles=("TUNE-X",))
    out = boot(tmp_path / "run", fake, folder, park=True)

    assert out["status"] == "ok", out
    assert sorted(out["park_recovery"]["restored"]) == sorted(stale["moved"])
    assert (Path(stale["park_dir"]) / jobs.PARK_RESTORED).is_file()
    assert out["park"]["park_dir"] != stale["park_dir"]          # a fresh park for this run
    assert names(folder) == sorted(bodies)                       # and every save is back at the end
    assert out["park"]["restore"]["verified"] is True


def test_boot_game_restores_a_stale_park_before_launching_with_the_flag_off(tmp_path, notices,
                                                                           monkeypatch):
    """M-1098: the recovery check runs on every job's start, flag or no flag."""
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)   # a crash, opt-in run
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(tiles=("TUNE-X",))
    out = boot(tmp_path / "run", fake, folder, park=False)

    assert out["status"] == "ok", out
    assert sorted(out["park_recovery"]["restored"]) == sorted(parked["moved"])
    assert names(folder) == sorted(bodies)                        # including the earlier park's saves
    assert (Path(parked["park_dir"]) / jobs.PARK_RESTORED).is_file()
    load = [c for c in out["screen_checks"] if c["check"] == "load"][0]
    assert load["solo"] is False                                  # not a solo run: the walk searched


def test_boot_game_refuses_an_unsafe_stale_park_and_names_the_restore_command(tmp_path, notices):
    folder = saves_tree(tmp_path)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    (Path(parked["park_dir"]) / "CAREER-MU2026").unlink()          # the park no longer adds up
    fake, _ = fake_madden(tiles=("TUNE-X",))
    out = boot(tmp_path / "run", fake, folder, park=False)

    assert out["status"] == "refused", out
    assert jobs.RESTORE_CMD in out["why"] and "cannot be restored" in out["why"]
    assert fake.key_log == []
    assert jobs.unrestored_park(folder) == Path(parked["park_dir"])


def test_another_saves_folder_job_restores_a_stale_park_first(tmp_path, notices, monkeypatch):
    """clone-save reads and writes the same folder, so it runs the same start-up recovery."""
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    folder = saves_tree(tmp_path)
    jobs.park_saves("CAREER-TUNE-P4A", folder=folder, watch=lambda: False)
    out = jobs.clone_save(make_pilot(tmp_path / "run", fake_madden()[0]), src="CAREER-TUNE-P4A",
                          dst="CAREER-TUNE-NEW", folder=folder)

    assert out["status"] == "ok", out
    assert len(out["park_recovery"]["restored"]) == 4
    assert "CAREER-MU2026" in names(folder)                       # the parked saves are back
    assert jobs.unrestored_park(folder) is None


def test_restore_saves_job_reports_what_came_back(tmp_path, notices):
    folder = saves_tree(tmp_path)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    out = jobs.restore_saves_job(make_pilot(tmp_path / "run", fake_madden()[0]), folder=folder,
                                 watcher=lambda: False)
    assert out["status"] == "ok", out
    assert sorted(out["restored"]) == sorted(parked["moved"])
    assert out["verified"] is True and out["already"] is False
    # a clean folder and an already-finished park are both no-ops, not failures
    assert jobs.restore_saves_job(make_pilot(tmp_path / "run2", fake_madden()[0]),
                                  folder=folder, watcher=lambda: False)["status"] == "ok"


def test_restore_saves_job_refuses_a_conflict(tmp_path, notices):
    folder = saves_tree(tmp_path)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    (folder / "CAREER-MU2026").write_bytes(b"conflict")
    out = jobs.restore_saves_job(make_pilot(tmp_path / "run", fake_madden()[0]),
                                 park_dir=parked["park_dir"], folder=folder, watcher=lambda: False)
    assert out["status"] == "refused" and "not overwriting" in out["why"]
    assert (folder / "CAREER-MU2026").read_bytes() == b"conflict"


# ------------------------------------------------------------------ the CLI
def test_cli_boot_game_park_saves_dry_run_moves_nothing(tmp_path, notices, monkeypatch):
    folder = saves_tree(tmp_path)
    monkeypatch.setattr(jobs, "saves_dir", lambda: folder)
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    fake, _ = fake_madden(tiles=("TUNE-X",))
    monkeypatch.setattr(cli, "Pilot", lambda catalog, run_dir, **kw: make_pilot(run_dir, fake))
    lines = []
    rc = cli.main(["boot-game", "--save", TARGET, "--park-saves", "--dry-run",
                   "--run-dir", str(tmp_path / "run")], out=lines.append)

    assert rc == 0, lines
    assert len(names(folder)) == 7 and not (tmp_path / jobs.PARK_DIRNAME).exists()
    assert any("park every other save" in line for line in lines)


def test_cli_restore_saves_dry_run_moves_nothing(tmp_path, notices, monkeypatch):
    folder = saves_tree(tmp_path)
    monkeypatch.setattr(jobs, "saves_dir", lambda: folder)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    fake, _ = fake_madden()
    monkeypatch.setattr(cli, "Pilot", lambda catalog, run_dir, **kw: make_pilot(run_dir, fake))
    rc = cli.main(["restore-saves", "--dry-run", "--run-dir", str(tmp_path / "run")],
                  out=lambda line: None)

    assert rc == 0
    assert names(folder) == ["CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE", "desktop.ini"]     # still parked
    result = json.loads((tmp_path / "run" / "result.json").read_text())
    assert result["status"] == "ok" and result["would_restore"] == 4
    assert result["park_dir"] == parked["park_dir"]

# ------------------------------------------- F1: a real FRANCHISE_LIST frame is not stray tiles
def fixture_frame(name, drop=()):
    """A committed live frame, optionally without some words (to model the parked one-tile list)."""
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    words = [w for w in data["words"] if w["text"] not in drop]
    return Frame(None, words, None, data.get("size"))


# The three tiles the captured frame shows beside the selected one. Dropping them leaves the real
# chrome (CURRENT FRANCHISES, the compact create button and the ACCEPT DELETE BACK footer) around
# one tile — exactly the frame a park leaves behind.
OTHER_TILES = ("TUNE-CHKA-AUTOSAVE", "TUNE-CHKA", "TUNE-CHECK-")


def test_the_list_chrome_on_a_real_frame_is_never_a_tile():
    """F1: every chrome word a real 0087 frame carries is a non-tile, and save names still are."""
    for chrome in ("CURRENT", "FRANCHISES", "CREATENPWLEAGUE", "ACCEPT", "DELETE", "BACK",
                   "LEAGUES", "11/12/2026", "PM"):
        assert jobs._tile_shaped(chrome) is False, chrome
    for tile in ("TUNE-CHKB", "TUNE-CHKA-AUTOSAVE", *OTHER_TILES):
        assert jobs._tile_shaped(tile) is True, tile


def test_sole_tile_load_reads_a_real_frame_and_does_not_mistake_its_footer_for_a_tile(tmp_path):
    """F1: on a real frame the one-tile path succeeds, so the park's read is not a silent fallback.

    The captured frame's footer carries `BACK` and its create button OCRs as `CREATENPWLEAGUE`;
    either one read as a tile made `_sole_tile_load` return None on every real run.
    """
    folder = tmp_path / "saves"
    folder.mkdir()
    (folder / "CAREER-TUNE-CHKB").write_bytes(b"chkb")
    (folder / "CAREER-TUNE-CHKB-AUTOSAVE").write_bytes(b"chkb-auto")
    fake, _ = fake_madden(tiles=("TUNE-CHKB",))
    pilot = make_pilot(tmp_path, fake)
    pilot.look()
    pilot.screen = "FRANCHISE_LIST"
    pilot.frame = fixture_frame("franchise_list_0087", drop=OTHER_TILES)

    assert jobs._sole_tile_load(pilot, "TUNE-CHKB", folder) is True
    # the safety net still works: the same frame with another tile left on disk is the walk's job
    assert jobs._sole_tile_load(pilot, "TUNE-CHKB", tmp_path / "saves") is True
    (folder / "CAREER-TUNE-P4A").write_bytes(b"p4a")
    assert jobs._sole_tile_load(pilot, "TUNE-CHKB", folder) is None


def test_boot_game_reads_the_one_tile_on_a_real_list_frame_and_skips_the_walk(tmp_path, notices,
                                                                            monkeypatch):
    """F1: the fake now draws the real footer, so a fallback is visible — the walk must not run."""
    folder = saves_tree(tmp_path)
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})

    def no_walk(*args, **kw):
        raise AssertionError("the sole-tile load must not fall back to the walk on a real frame")

    monkeypatch.setattr(jobs, "_walk_to_tile", no_walk)
    fake, _ = fake_madden(tiles=("TUNE-X",))
    # the fake draws the real chrome (its omission is what hid F1): title, create button, footer
    assert {"CURRENT FRANCHISES", "CREATE NEW LEAGUE", "ACCEPT DELETE BACK"} <= set(
        fake.lines("FRANCHISE_LIST"))
    out = boot(tmp_path / "run", fake, folder, park=True)

    assert out["status"] == "ok", out
    load = [c for c in out["screen_checks"] if c["check"] == "load"][0]
    assert load["solo"] is True


def test_boot_game_reports_solo_from_the_load_not_from_the_park(tmp_path, notices, monkeypatch):
    """F1 second half: a park that ran but fell back to the walk records `solo: false`."""
    folder = saves_tree(tmp_path)
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(tiles=("TUNE-X", "TUNE-OLD"))    # a stale tile the park did not leave
    out = boot(tmp_path / "run", fake, folder, park=True)

    assert out["status"] == "ok", out
    assert out["screen_checks"][0]["check"] == "park" and out["screen_checks"][0]["moved"] == 4
    load = [c for c in out["screen_checks"] if c["check"] == "load"][0]
    assert load["solo"] is False                          # the walk found it, and says so


# ------------------------------------------- F2: launch is a saves-folder job too
def test_launch_restores_a_stale_park_before_it_starts_anything(tmp_path, notices, monkeypatch):
    """F2: M-1098's rule — recover before any job that touches the saves folder, `launch` included."""
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)

    seen = []
    fake, _ = fake_madden(start="MAIN_MENU")
    out = jobs.launch(make_pilot(tmp_path / "run", fake), pack="Mu Test", folder=folder,
                      watcher=lambda: False, run=lambda argv: seen.append(names(folder)),
                      madden_running=lambda: False, manager_running=lambda: False,
                      process_identity=lambda: None, fingerprint=lambda pack: None)

    assert out["status"] == "ok", out
    assert sorted(out["park_recovery"]["restored"]) == sorted(parked["moved"])
    assert seen and seen[0] == sorted(bodies)             # the saves were back before the launch
    assert names(folder) == sorted(bodies)
    assert jobs.unrestored_park(folder) is None


def test_launch_refuses_an_unsafe_park_before_the_launcher_runs(tmp_path, notices, monkeypatch):
    """F2: an unsafe park is a refusal naming `restore-saves`, and Madden is never started."""
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    folder = saves_tree(tmp_path)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    (Path(parked["park_dir"]) / "CAREER-MU2026").unlink()
    ran = []
    fake, _ = fake_madden(start="MAIN_MENU")
    out = jobs.launch(make_pilot(tmp_path / "run", fake), folder=folder, watcher=lambda: False,
                      run=ran.append, madden_running=lambda: False, manager_running=lambda: False)

    assert out["status"] == "refused", out
    assert jobs.RESTORE_CMD in out["why"] and "cannot be restored" in out["why"]
    assert ran == [] and fake.key_log == []
    assert jobs.unrestored_park(folder) == Path(parked["park_dir"])


# ------------------------------------------- F3: a stuck rollback stays visible, and names right
def test_a_stuck_rollback_stays_visible_to_recover_park_and_restore_saves(tmp_path, monkeypatch):
    """F3: a file that could not move back is still owed, so the park must not be marked finished."""
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}
    real_rename = os.rename

    def rename(src, dst):
        here, there = Path(src), Path(dst)
        if here.parent == folder and here.name == "CAREER-TUNE-P4A":
            raise PermissionError(13, "The process cannot access the file", str(src))
        if here.parent != folder and here.name == "CAREER-MU2026":
            raise PermissionError(13, "still locked", str(src))
        return real_rename(src, dst)

    monkeypatch.setattr(jobs.os, "rename", rename)
    out = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    monkeypatch.undo()

    assert not out["ok"] and out["stuck"] == ["CAREER-MU2026"] and jobs.RESTORE_CMD in out["why"]
    park = Path(out["park_dir"])
    assert not (park / jobs.PARK_RESTORED).exists()          # not finished: the file is still owed
    assert jobs.unrestored_park(folder) == park
    assert (park / "CAREER-MU2026").is_file()
    # and the next run's recovery is what puts it back, byte for byte
    info, why = jobs.recover_park(folder, watch=lambda: False, log=lambda line: None)
    assert why is None and info["restored"] == ["CAREER-MU2026"], (info, why)
    assert names(folder) == sorted(bodies)
    assert (folder / "CAREER-MU2026").read_bytes() == bodies["CAREER-MU2026"]
    assert jobs.unrestored_park(folder) is None


def test_restore_names_the_file_that_failed_not_one_that_already_came_back(tmp_path, monkeypatch):
    """F3: the rollback reuses its loop variable — the refusal must name the file that raised."""
    folder = tmp_path / "saves"
    folder.mkdir()
    for name in ("CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE", "CAREER-AAA", "CAREER-BBB", "CAREER-CCC"):
        (folder / name).write_bytes(name.encode())
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    assert sorted(parked["moved"]) == ["CAREER-AAA", "CAREER-BBB", "CAREER-CCC"]
    park = Path(parked["park_dir"])
    real_rename = os.rename

    def rename(src, dst):
        if Path(src).parent == park and Path(src).name == "CAREER-BBB":
            raise PermissionError(13, "The process cannot access the file", str(src))
        return real_rename(src, dst)

    monkeypatch.setattr(jobs.os, "rename", rename)
    out = jobs.restore_saves(park_dir=park, folder=folder, watch=lambda: False)
    monkeypatch.undo()

    assert not out["ok"]
    assert "CAREER-BBB" in out["why"] and "CAREER-AAA" not in out["why"]
    assert (park / "CAREER-BBB").is_file()                   # still parked, never lost
    assert (park / "CAREER-AAA").is_file()                   # the one that came back is parked again
    assert not (park / jobs.PARK_RESTORED).exists()


# ------------------------------------------- F4/F5: the small ones
def test_recover_park_logs_through_its_callers_log(tmp_path):
    """F4: one line saying what was restored goes to the caller's log, not only to stdout."""
    folder = saves_tree(tmp_path)
    jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    lines = []
    info, why = jobs.recover_park(folder, watch=lambda: False, log=lines.append)
    assert why is None and info["restored"]
    assert len(lines) == 1 and "restored" in lines[0] and "Mu Saves Parked" in lines[0]


def test_restore_saves_is_a_registered_job():
    """F5: every other job is in JOBS, and `restore-saves` is what the crash recovery runs."""
    assert jobs.JOBS["restore-saves"] is jobs.restore_saves_job
    assert set(jobs.JOBS) == {"launch", "clone-save", "sim-season", "advance", "watch-game",
                              "boot-game", "restore-saves", "catch-up", "set-setting", "verify-mods",
                              "quit", "draft-class"}


# ------------------------------------------- F6: the hand-back carries the park's outcome
def test_boot_game_handback_carries_the_park_restore(tmp_path, notices, monkeypatch):
    """F6: handback.json is written before `finally` restores, so it used to omit park.restore."""
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}

    class UnseenMadden(ScriptedMadden):
        """An uncatalogued frame after PLAY SEASON GAME: boot-game's non-safety hand-back."""

        def on_key(self, name):
            if self.screen == "HUB_GAMEDAY" and name == self.keymap.get("select", "space"):
                self.screen = "SECRET_SCREEN"
                return
            super().on_key(name)

    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake = UnseenMadden(CAT, tiles=("TUNE-X",), week=1, out=lambda s: None)
    out = boot(tmp_path / "run", fake, folder, park=True)

    assert out["status"] == "handback", out
    handback = json.loads((tmp_path / "run" / jobs.HANDBACK_FILE).read_text())
    assert handback["park"]["restore"]["ok"] is True
    assert sorted(handback["park"]["restore"]["restored"]) == sorted(out["park"]["moved"])
    assert handback["park"]["restore"] == out["park"]["restore"]    # one outcome, both files
    assert names(folder) == sorted(bodies)


def test_sole_tile_load_trusts_sole_unparked_save_on_ocr_digit_misread(tmp_path):
    """M-3614: when the saves folder holds only the target (+ optional -AUTOSAVE), an OCR digit
    misread like TUNE-P6SH3 for TUNE-P5SH3 is trusted and aliased so confirm_on accepts it."""
    folder = tmp_path / "saves"
    folder.mkdir()
    (folder / "CAREER-TUNE-P5SH3").write_bytes(b"p5sh3")
    (folder / "CAREER-TUNE-P5SH3-AUTOSAVE").write_bytes(b"p5sh3-auto")
    fake, _ = fake_madden(tiles=("TUNE-P6SH3", "TUNE-P5SH3-AUTOSAVE"))
    pilot = make_pilot(tmp_path, fake)
    pilot.look()
    assert jobs._sole_tile_load(pilot, "TUNE-P5SH3", folder) is True
    assert pilot.tile_aliases.get("TUNE-P5SH3") == ["TUNE-P6SH3"]
    pilot.confirm_on("FRANCHISE_LIST", "TUNE-P5SH3")


def test_advance_park_saves_parks_uses_sole_tile_and_restores(tmp_path, notices, monkeypatch):
    """M-3614: advance --park-saves parks other saves, uses _sole_tile_load, and restores on exit."""
    folder = saves_tree(tmp_path)
    bodies = {p.name: p.read_bytes() for p in folder.iterdir()}
    fake, _ = fake_madden(tiles=("TUNE-X",), week=1)
    pilot = make_pilot(tmp_path, fake)
    monkeypatch.setattr(
        jobs, "_save_header",
        lambda path: {"year": 2026, "phase": "WEEK", "week": fake.week},
    )
    monkeypatch.setattr(jobs, "_is_expected_next_stop", lambda a, b: True)
    real_sim = jobs._sim_one_week
    auto = folder / f"{TARGET}-AUTOSAVE"

    def sim(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        result = real_sim(pilot, timeout=timeout, fingerprint=fingerprint)
        auto.write_bytes(b"x-auto-2")       # Madden writes the autosave on the advance
        return result

    monkeypatch.setattr(jobs, "_sim_one_week", sim)
    out = jobs.advance(pilot, save=TARGET, watcher=lambda: False, folder=folder,
                       preflight=False, park=True)
    assert out["status"] == "ok"
    assert out["park"]["ok"] is True and out["park"]["restore"]["ok"] is True
    assert names(folder) == sorted(bodies)
    assert jobs.unrestored_park(folder) is None


def test_recover_park_skips_active_season_loop_park(tmp_path, monkeypatch):
    """M-3614: MU_PILOT_ACTIVE_PARK tells recover_park not to undo season_loop's active park."""
    folder = saves_tree(tmp_path)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    monkeypatch.setenv("MU_PILOT_ACTIVE_PARK", parked["park_dir"])
    info, why = jobs.recover_park(folder, watch=lambda: False)
    assert (info, why) == ({}, None)
    assert jobs.unrestored_park(folder) == Path(parked["park_dir"])


def test_park_saves_only_moves_career_files_and_survives_profile_rewrite(tmp_path):
    """M-3620 F2: PROFILE-MADDEN, ROSTER-Official and subdirectories stay in place untouched."""
    folder = tmp_path / "saves"
    folder.mkdir()
    (folder / "CAREER-TUNE-P5SH3").write_bytes(b"target")
    (folder / "CAREER-MU2026").write_bytes(b"mu2026")
    (folder / "CAREER-MUBASE").write_bytes(b"mubase")
    (folder / "PROFILE-MADDEN").write_bytes(b"profile-v1")
    (folder / "ROSTER-Official").write_bytes(b"roster-v1")
    (folder / "ExtraDir").mkdir()

    parked = jobs.park_saves("CAREER-TUNE-P5SH3", folder=folder, watch=lambda: False)
    assert parked["ok"] is True
    assert sorted(parked["moved"]) == ["CAREER-MU2026", "CAREER-MUBASE"]
    assert names(folder) == ["CAREER-TUNE-P5SH3", "ExtraDir", "PROFILE-MADDEN", "ROSTER-Official"]

    # Madden rewrites PROFILE-MADDEN during the season: restore still succeeds cleanly.
    (folder / "PROFILE-MADDEN").write_bytes(b"profile-v2")
    restored = jobs.restore_saves(park_dir=parked["park_dir"], folder=folder, watch=lambda: False)
    assert restored["ok"] is True
    assert (folder / "CAREER-MU2026").read_bytes() == b"mu2026"
    assert (folder / "CAREER-MUBASE").read_bytes() == b"mubase"
    assert (folder / "PROFILE-MADDEN").read_bytes() == b"profile-v2"


def test_recover_park_refuses_live_owner_and_ignores_stale_active_env(tmp_path, monkeypatch):
    """M-3620 F3 & F4: live owner PID refuses; dead owner PID restores even if MU_PILOT_ACTIVE_PARK is set."""
    import socket
    folder = saves_tree(tmp_path)
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    manifest_path = Path(parked["park_dir"]) / jobs.PARK_MANIFEST
    manifest = json.loads(manifest_path.read_text())
    assert manifest["pid"] == os.getpid() and manifest["host"] == socket.gethostname()

    # F3: another live PID on this host owns the park -> recover_park refuses without restoring.
    manifest["pid"] = 999999
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.setattr(jobs, "_pid_alive", lambda pid: pid == 999999)
    info, why = jobs.recover_park(folder, watch=lambda: False)
    assert why and "refusing to restore" in why
    assert jobs.unrestored_park(folder) == Path(parked["park_dir"])

    # F4: dead owner PID + stale MU_PILOT_ACTIVE_PARK -> recover_park restores the crashed park.
    monkeypatch.setenv("MU_PILOT_ACTIVE_PARK", parked["park_dir"])
    monkeypatch.setattr(jobs, "_pid_alive", lambda pid: False)
    info, why = jobs.recover_park(folder, watch=lambda: False)
    assert why is None and sorted(info["restored"]) == sorted(parked["moved"])
    assert jobs.unrestored_park(folder) is None


def test_sole_tile_load_bounds_alias_and_rejects_parked_or_other_saves(tmp_path, capsys):
    """M-3620 F5 & M-3622: accept <=2 glyph-confusable OCR misreads; reject non-confusable, length-diff, parked."""
    folder = tmp_path / "saves"
    folder.mkdir()
    (folder / "CAREER-TUNE-P5SH3").write_bytes(b"p5sh3")
    (folder / "CAREER-TUNE-P5SH3-AUTOSAVE").write_bytes(b"p5sh3-auto")
    (folder / "CAREER-TUNE-P5SH2").write_bytes(b"p5sh2")
    parked = jobs.park_saves("CAREER-TUNE-P5SH3", folder=folder, watch=lambda: False)
    assert parked["ok"] is True

    # Legitimate 1-char confusable misread (5 -> 6) is accepted and logged.
    fake, _ = fake_madden(tiles=("TUNE-P6SH3", "TUNE-P5SH3-AUTOSAVE"))
    pilot = make_pilot(tmp_path / "ok", fake)
    pilot.look()
    assert jobs._sole_tile_load(pilot, "TUNE-P5SH3", folder) is True
    assert pilot.tile_aliases.get("TUNE-P5SH3") == ["TUNE-P6SH3"]
    assert "trusting sole save TUNE-P5SH3 for OCR read TUNE-P6SH3" in capsys.readouterr().out

    # Parked save name, non-confusable 1-char diff, and wrong-length reads are all refused.
    for bad_tile in ("TUNE-P5SH2", "TUNE-ZZZZZZ", "TUNE-P5SH33"):
        fake, _ = fake_madden(tiles=(bad_tile,))
        pilot = make_pilot(tmp_path / f"bad_{bad_tile}", fake)
        pilot.look()
        assert jobs._sole_tile_load(pilot, "TUNE-P5SH3", folder) is None, bad_tile

    # An AUTOSAVE tile whose base is a different save is refused.
    fake, _ = fake_madden(tiles=("TUNE-P5SH3", "TUNE-P5SH2-AUTOSAVE"))
    pilot = make_pilot(tmp_path / "bad_auto", fake)
    pilot.look()
    assert jobs._sole_tile_load(pilot, "TUNE-P5SH3", folder) is None


def test_restore_saves_refuses_live_owner_unless_forced(tmp_path, monkeypatch):
    """M-3629 G1: restore_saves() and restore-saves CLI refuse a live foreign owner unless --force-live-owner."""
    import hashlib
    import subprocess
    from tools.madden_pilot.__main__ import main

    folder = saves_tree(tmp_path)
    before_sha = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
    parked = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    assert parked["ok"] is True
    manifest_path = Path(parked["park_dir"]) / jobs.PARK_MANIFEST
    manifest = json.loads(manifest_path.read_text())

    # Own PID (season_loop finally path) still restores without force.
    assert jobs.restore_saves(park_dir=parked["park_dir"], folder=folder, watch=lambda: False, dry_run=True)["ok"] is True

    proc = subprocess.Popen(["sleep", "60"])
    try:
        manifest["pid"] = proc.pid
        manifest_path.write_text(json.dumps(manifest))

        # Both live and dry_run refuse, naming the PID and ps -p, leaving parked files untouched.
        res_dry = jobs.restore_saves(folder=folder, watch=lambda: False, dry_run=True)
        assert res_dry["ok"] is False and str(proc.pid) in res_dry["why"] and f"ps -p {proc.pid}" in res_dry["why"]
        res_live = jobs.restore_saves(folder=folder, watch=lambda: False)
        assert res_live["ok"] is False and str(proc.pid) in res_live["why"]
        assert jobs.unrestored_park(folder) == Path(parked["park_dir"])

        # CLI without --force-live-owner exits 1; with --force-live-owner exits 0 and restores.
        monkeypatch.setenv("MADDEN_SAVES_DIR", str(folder))
        monkeypatch.setattr(jobs, "watcher_running", lambda: False)
        assert main(["restore-saves", "--run-dir", str(tmp_path / "cli_refuse")]) == 1
        assert jobs.unrestored_park(folder) == Path(parked["park_dir"])
        assert main(["restore-saves", "--force-live-owner", "--run-dir", str(tmp_path / "cli_force")]) == 0
        assert jobs.unrestored_park(folder) is None
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()

    after_sha = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
    assert after_sha == before_sha

    # Also verify dead owner restores normally without --force-live-owner.
    parked2 = jobs.park_saves(TARGET, folder=folder, watch=lambda: False)
    m2_path = Path(parked2["park_dir"]) / jobs.PARK_MANIFEST
    m2 = json.loads(m2_path.read_text())
    sleeper = subprocess.Popen(["sleep", "60"])
    m2["pid"] = sleeper.pid
    m2_path.write_text(json.dumps(m2))
    sleeper.kill()
    sleeper.wait()
    res_dead = jobs.restore_saves(folder=folder, watch=lambda: False)
    assert res_dead["ok"] is True
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()} == before_sha
