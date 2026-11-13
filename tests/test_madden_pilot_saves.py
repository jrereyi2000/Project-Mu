"""Parking the saves folder for a boot-game run (MADDEN_PILOT.md §5.1, JR 2026-11-13).

`boot-game --park-saves` moves every save but the target (and its autosave) into the sibling
`Mu Saves Parked/<timestamp>/`, so CURRENT FRANCHISES has one save to load, and restores them in a
`finally`; `restore-saves` is the crash-recovery half. Every test uses a temp saves tree: no PC, no
Madden, no real save and no real `Mu Saves Parked/` folder is touched.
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
from tools.madden_pilot.screens import load_catalog

CAT = load_catalog()
TARGET = "CAREER-TUNE-X"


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
    assert names(folder) == ["CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE"]
    assert out["counts"] == {"before": 7, "after": 2}
    # the park is the saves folder's sibling, one timestamped folder per run
    park = Path(out["park_dir"])
    assert park.parent == tmp_path / jobs.PARK_DIRNAME
    assert names(park) == sorted(["CAREER-TUNE-P4A", "CAREER-TUNE-P4A-AUTOSAVE", "CAREER-MU2026",
                                  "CAREER-2029SB", "desktop.ini", jobs.PARK_MANIFEST])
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
    assert names(folder) == ["CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE"]   # nothing else moved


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
    assert names(folder) == ["CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE"]      # still parked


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
                                           "CAREER-MU2026", "CAREER-2029SB", "desktop.ini"])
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
    assert out["screen_checks"][0]["moved"] == 5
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
    # the hub reads week 2 while the save holds week 1: the designed hand-back, after the park
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(tiles=("TUNE-X",), week=2)
    out = boot(tmp_path / "run", fake, folder, park=True)

    assert out["status"] == "handback" and out["kind"] == "Stuck", out
    assert names(folder) == sorted(bodies)                        # every save is back
    assert jobs.unrestored_park(folder) is None
    record = json.loads((tmp_path / "run" / "park.json").read_text())
    assert record["restore"]["ok"] is True and len(record["restore"]["restored"]) == 5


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
    assert len(out["park_recovery"]["restored"]) == 5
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
    assert names(folder) == ["CAREER-TUNE-X", "CAREER-TUNE-X-AUTOSAVE"]     # still parked
    result = json.loads((tmp_path / "run" / "result.json").read_text())
    assert result["status"] == "ok" and result["would_restore"] == 5
    assert result["park_dir"] == parked["park_dir"]
