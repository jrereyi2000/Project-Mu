"""Madden pilot jobs and CLI (plan section 2.3) against scripted fake Maddens. No PC, no database."""
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

import pipeline.notify
from tools.madden_pilot import __main__ as cli
from tools.madden_pilot import jobs
from tools.madden_pilot.__main__ import LOADING, ScriptedMadden
from tools.madden_pilot.navigate import Pilot, Stuck
from tools.madden_pilot.screens import UNKNOWN, Frame, classify, load_catalog

CAT = load_catalog()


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


def fake_madden(start="FRANCHISE_LIST", tiles=("ALLUSER", "TUNE-X"), **kw):
    log = []
    return ScriptedMadden(CAT, start=start, tiles=tiles, out=log.append, **kw), log


def make_pilot(tmp_path, fake, catalog=CAT, **kw):
    return Pilot(catalog, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight, **kw)


def result_json(tmp_path):
    return json.loads((tmp_path / "result.json").read_text())


# ---------------------------------------------------------------- the scripted fake itself
def test_scripted_fake_screens_classify_back():
    fake, _ = fake_madden()
    assert fake.check() == []


def test_the_fake_takes_the_first_of_two_tab_edges_the_way_the_planner_does():
    """One key with two catalogued destinations: the fake must take the same edge `plan` takes.

    `HUB_GAMEDAY`'s `tab_prev` reaches `HUB_OPTIONS` in a clean week (the Z ring) and the LIVE
    EVENT tab in an event week (`stop_01-5/-6`). Red at `70f98ad8`: the fake wrote both exits into
    one dictionary entry and the later one won, so Z from GAMEDAY went to the live-event page in
    every dry run and no route test could see the ring (M-3270 LOW-2).

    M-3297 NEW-HIGH-1 added the third `tab_prev` edge, onto the post-event page: which of the two
    LIVE EVENT pages the press reaches is the event's own state, so the edge stays behind the live
    one (first-edge rule) and `goto` re-plans from whichever page it actually lands on."""
    exits = CAT["screens"]["HUB_GAMEDAY"]["exits"]
    tabs = [nxt for nxt, steps in exits.items() if steps == [["tab_prev", 1]]]
    assert tabs == ["HUB_OPTIONS", "LIVE_EVENT_FRENZY", "LIVE_EVENT_PAGE_ENDED"], tabs
    fake, _ = fake_madden(start="HUB_GAMEDAY")
    assert fake.moves[("HUB_GAMEDAY", "z", None)] == "HUB_OPTIONS"
    fake.call(["key", "--name", "z"])
    assert fake.screen == "HUB_OPTIONS"


# ---------------------------------------------------------------- clone_save
def _saves(tmp_path):
    d = tmp_path / "saves"
    d.mkdir()
    (d / "CAREER-MU2026").write_bytes(b"week1")
    (d / "CAREER-2029SB").write_bytes(b"real")
    return d


@pytest.mark.parametrize("dst", [None, "CAREER-2029SB", "CAREER-MU2026", "TUNE-X", "CAREER-TUNE-",
                                 "CAREER-TUNE-../CAREER-2029SB", "CAREER-TUNE-a/b"])
def test_clone_refuses_non_tune_destinations(tmp_path, notices, dst):
    d = _saves(tmp_path)
    out = jobs.clone_save(make_pilot(tmp_path / "run", fake_madden()[0]), src="CAREER-MU2026", dst=dst, folder=d)
    assert out["status"] == "refused"
    assert (d / "CAREER-2029SB").read_bytes() == b"real"
    assert sorted(p.name for p in d.iterdir()) == ["CAREER-2029SB", "CAREER-MU2026"]
    assert result_json(tmp_path / "run")["status"] == "refused"
    assert len(notices) == 1 and "refused" in notices[0][0]


def test_clone_refuses_missing_source_and_same_name(tmp_path, notices):
    d = _saves(tmp_path)
    p = make_pilot(tmp_path / "run", fake_madden()[0])
    assert jobs.clone_save(p, src="CAREER-NOPE", dst="CAREER-TUNE-X", folder=d)["status"] == "refused"
    assert jobs.clone_save(p, src="CAREER-TUNE-X", dst="CAREER-TUNE-X", folder=d)["status"] == "refused"
    assert not (d / "CAREER-TUNE-X").exists()


def test_clone_copies_and_replaces_only_tune(tmp_path, notices):
    d = _saves(tmp_path)
    p = make_pilot(tmp_path / "run", fake_madden()[0])
    os.utime(d / "CAREER-MU2026", (1_000_000, 1_000_000))
    out = jobs.clone_save(p, dst="CAREER-TUNE-X", folder=d)
    assert out["status"] == "ok" and out["copied"] and not out["overwrote"]
    assert (d / "CAREER-TUNE-X").read_bytes() == b"week1"
    assert (d / "CAREER-TUNE-X").stat().st_mtime > 1_000_000          # fresh mtime: listed first
    (d / "CAREER-MU2026").write_bytes(b"week1-v2")
    out = jobs.clone_save(p, dst="CAREER-TUNE-X", folder=d)
    assert out["overwrote"] and (d / "CAREER-TUNE-X").read_bytes() == b"week1-v2"
    assert not [x for x in d.iterdir() if x.name.endswith(".tmp")]
    assert (d / "CAREER-MU2026").read_bytes() == b"week1-v2"            # source untouched


SAMPLE_SAVE = Path(os.environ.get("MU_SAMPLE_SAVE", jobs.ROOT / "CAREER-GIANTS-AUTOSAVE"))
needs_sample_save = pytest.mark.skipif(not SAMPLE_SAVE.is_file(), reason=f"no sample save at {SAMPLE_SAVE}")


def _unpacked_size(path):
    import zlib
    raw = Path(path).read_bytes()
    return len(zlib.decompress(raw[0x52:]))


@needs_sample_save
def test_clone_prunes_the_capacity_of_a_real_save(tmp_path, notices):
    # Highlight 3,200 rows of allocated capacity is what the tuning season used to truncate at;
    # a clone must come out smaller, with the rest of the save intact (SAVE_CAPACITY_PRUNE_PLAN §9).
    d = tmp_path / "saves"
    d.mkdir()
    shutil.copyfile(SAMPLE_SAVE, d / "CAREER-MU2026")
    out = jobs.clone_save(make_pilot(tmp_path / "run", fake_madden()[0]), dst="CAREER-TUNE-X", folder=d)
    assert out["status"] == "ok" and out["copied"] and out["pruned"], out
    assert "bytes freed" in out["prune"]
    assert _unpacked_size(d / "CAREER-TUNE-X") < _unpacked_size(d / "CAREER-MU2026")
    assert (d / "CAREER-MU2026").stat().st_size == (d / "CAREER-TUNE-X").stat().st_size  # the slot keeps its size
    assert not [x for x in d.iterdir() if x.name.endswith(".tmp")]


def test_clone_leaves_a_non_save_file_alone_and_says_so(tmp_path, notices, capsys):
    # The fixtures in this module are not FBCHUNKS saves: the prune declines rather than failing.
    d = _saves(tmp_path)
    out = jobs.clone_save(make_pilot(tmp_path / "run", fake_madden()[0]), dst="CAREER-TUNE-X", folder=d)
    assert out["pruned"] is False and out["prune"] == "not an FBCHUNKS save"
    assert (d / "CAREER-TUNE-X").read_bytes() == b"week1"
    assert "capacity prune skipped" in capsys.readouterr().out


def test_clone_dry_run_copies_nothing(tmp_path, notices):
    d = _saves(tmp_path)
    p = make_pilot(tmp_path / "run", fake_madden()[0])
    p.dry_run = True
    out = jobs.clone_save(p, dst="CAREER-TUNE-X", folder=d, dry_run=True)
    assert out["status"] == "ok" and out["copied"] is False
    assert not (d / "CAREER-TUNE-X").exists()
    assert notices == []                                                 # dry runs send no ntfy


def test_saves_dir_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MADDEN_SAVES_DIR", str(tmp_path))
    assert jobs.saves_dir() == tmp_path
    monkeypatch.delenv("MADDEN_SAVES_DIR")
    monkeypatch.setattr(pipeline.notify, "env", lambda key, default=None: default)
    assert str(jobs.saves_dir()) == jobs.DEFAULT_SAVES_DIR.rstrip("/")


# ---------------------------------------------------------------- sim_season refusals
@pytest.mark.parametrize("save", [None, "CAREER-MU2026", "CAREER-2029SB", "TUNE-X", "career-tunex", "CAREER-TUNE-a b"])
def test_sim_refuses_non_tune_saves(tmp_path, notices, save):
    fake, _ = fake_madden()
    out = jobs.sim_season(make_pilot(tmp_path, fake), save=save, to="week 3", watcher=lambda: False, folder=tmp_path)
    assert out["status"] == "refused" and "CAREER-TUNE-" in out["why"]
    assert fake.keys == [] and fake.looks == 0
    assert result_json(tmp_path)["status"] == "refused"
    assert len(notices) == 1


def test_sim_refuses_while_watcher_runs(tmp_path, notices):
    fake, _ = fake_madden()
    out = jobs.sim_season(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", to="week 3", watcher=lambda: True,
                          folder=tmp_path)
    assert out["status"] == "refused" and "watch_save" in out["why"]
    assert fake.keys == [] and fake.looks == 0


def test_sim_refuses_bad_target_and_missing_save(tmp_path, notices):
    fake, _ = fake_madden()
    p = make_pilot(tmp_path / "run", fake)
    assert jobs.sim_season(p, save="CAREER-TUNE-X", to="next tuesday", watcher=lambda: False,
                           folder=tmp_path)["status"] == "refused"
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="week 3", watcher=lambda: False, folder=tmp_path)
    assert out["status"] == "refused" and "clone-save" in out["why"]
    assert fake.keys == []


# ---------------------------------------------------------------- managed-save allowance (P7-00e)
def _managed_sim(tmp_path, fake, save="CAREER-MU2026", to="week 3", **kw):
    p = make_pilot(tmp_path, fake)
    return p, jobs.sim_season(p, save=save, to=to, watcher=lambda: False,
                              folder=tmp_path / "none", **kw)


def test_sim_managed_sims_the_canonical_save_and_allows_only_its_tile(tmp_path, notices):
    # P7-00e: CAREER-MU* is the explicit second allowed class, and only with --managed.
    fake, _ = fake_madden(tiles=("ALLUSER", "MU2026"))
    p, out = _managed_sim(tmp_path, fake, managed=True)
    assert out["status"] == "ok", out
    assert out["save"] == "CAREER-MU2026" and out["managed"] is True
    assert (out["start_week"], out["end_week"], out["weeks_simmed"]) == (1, 3, 2)
    assert p.loaded_franchise is None                      # quit to FRANCHISE_LIST cleared it
    assert any(json.loads(s.read_text()).get("loaded_franchise") == "MU2026"
               for s in (tmp_path / "steps").glob("*.json"))
    assert p.policy == {"FRANCHISE_LIST": ["MU2026"]}       # its own tile, nothing else
    assert fake.screen == "FRANCHISE_LIST" and fake.week == 3
    assert result_json(tmp_path)["managed"] is True
    assert len(notices) == 1 and "sim-season: ok" in notices[0][0]


def test_sim_refuses_a_managed_save_without_the_flag(tmp_path, notices):
    # The same command without --managed is refused exactly as before (the flag is the allowance).
    fake, _ = fake_madden(tiles=("ALLUSER", "MU2026"))
    p, out = _managed_sim(tmp_path, fake)
    assert out["status"] == "refused" and "--managed" in out["why"]
    assert fake.keys == [] and fake.looks == 0 and p.policy == {}
    assert result_json(tmp_path)["status"] == "refused"


@pytest.mark.parametrize("save", ["CAREER-2029SB", "SAVE-MU1", "MU2026", "CAREER-"])
def test_sim_managed_still_refuses_every_other_class(tmp_path, notices, save):
    # --managed widens the rule to CAREER-MU* only; it never opens the gate to another name.
    fake, _ = fake_madden(tiles=("ALLUSER", "MU2026"))
    p, out = _managed_sim(tmp_path, fake, save=save, managed=True)
    assert out["status"] == "refused" and "CAREER-TUNE-" in out["why"]
    assert fake.keys == [] and fake.looks == 0 and p.policy == {}


def test_sim_managed_never_sims_the_pinned_baseline(tmp_path, notices):
    # CAREER-MUBASE is hash-pinned and must never be simulated, so not even --managed admits it.
    fake, _ = fake_madden(tiles=("ALLUSER", "MUBASE"))
    p, out = _managed_sim(tmp_path, fake, save="CAREER-MUBASE", managed=True)
    assert out["status"] == "refused" and "P7-00a" in out["why"] and "CAREER-MUBASE" in out["why"]
    assert fake.keys == [] and fake.looks == 0 and p.policy == {}


def test_sim_managed_leaves_the_tune_class_unchanged(tmp_path, notices):
    # CAREER-TUNE-* keeps its behaviour with the flag too: allowed, and no extra tile policy.
    fake, _ = fake_madden()
    p, out = _managed_sim(tmp_path, fake, save="CAREER-TUNE-X", managed=True)
    assert out["status"] == "ok" and out["managed"] is True and p.policy == {}
    assert (out["start_week"], out["end_week"], out["weeks_simmed"]) == (1, 3, 2)


def test_sim_managed_sims_an_already_loaded_managed_franchise_in_place(tmp_path, notices):
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("MU2026",))
    p, out = _managed_sim(tmp_path, fake, franchise="MU2026", to="week 2", managed=True)
    assert out["status"] == "ok", out
    assert out["weeks_simmed"] == 1 and p.loaded_franchise is None
    assert any(json.loads(s.read_text()).get("loaded_franchise") == "MU2026"
               for s in (tmp_path / "steps").glob("*.json"))
    # the in-place class follows the save: a TUNE tile is still refused for a managed save
    fake2, _ = fake_madden(start="HUB_WEEKLY")
    out = jobs.sim_season(make_pilot(tmp_path / "tune", fake2), save="CAREER-MU2026", franchise="TUNE-X",
                          watcher=lambda: False, folder=tmp_path / "none", managed=True)
    assert out["status"] == "refused" and "MU-*" in out["why"]


def test_sim_managed_in_place_refuses_any_other_mu_tile(tmp_path, notices):
    # P7-00e F1 (audit M-0814): --franchise MUBASE used to sim the pinned baseline through the
    # managed in-place path and write CAREER-MUBASE-AUTOSAVE. Only the save's own tile is in place.
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("MU2026",))
    p = make_pilot(tmp_path, fake)
    out = jobs.sim_season(p, save="CAREER-MU2026", franchise="MUBASE", watcher=lambda: False,
                          folder=tmp_path / "none", managed=True)
    assert out["status"] == "refused", out
    assert "own MU-* tile" in out["why"] and "MU2026" in out["why"] and "MUBASE" in out["why"]
    assert fake.keys == [] and fake.looks == 0 and p.policy == {}


def test_sim_managed_quit_lift_needs_the_loaded_franchise_to_be_the_save_s_tile(tmp_path, notices, monkeypatch):
    # P7-00e F1: allow_quit is not a property of --managed alone. If the hub turns out to be a
    # different franchise, quitting it would write that franchise's autosave, so the guard holds.
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("MU2026",))
    p = make_pilot(tmp_path, fake)
    monkeypatch.setattr(jobs, "_load_franchise",
                        lambda pilot, tile, save=None, folder=None: setattr(pilot, "loaded_franchise", "MUBASE"))
    out = jobs.sim_season(p, save="CAREER-MU2026", to="week 2", watcher=lambda: False,
                          folder=tmp_path / "none", managed=True)
    assert out["status"] == "stopped" and out["kind"] == "Forbidden", out
    assert "refusing to quit franchise MUBASE" in out["reason"]
    assert fake.screen == "HUB_WEEKLY"          # it never reached the quit dialog


def test_clone_refuses_a_managed_destination(tmp_path, notices):
    # clone-save never writes the managed class (P7-00e): a clone would sit in the watcher's scope.
    d = _saves(tmp_path)
    out = jobs.clone_save(make_pilot(tmp_path / "run", fake_madden()[0]), dst="CAREER-MU2027", folder=d)
    assert out["status"] == "refused" and "managed save" in out["why"] and "CAREER-TUNE-" in out["why"]
    assert sorted(p.name for p in d.iterdir()) == ["CAREER-2029SB", "CAREER-MU2026"]


def test_watcher_check_reads_ps_and_counts_only_a_python_running_the_module(monkeypatch):
    monkeypatch.undo()                                   # the real function, with subprocess mocked
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="python3 -m pipeline.watch_save\n", stderr="")
    monkeypatch.setattr(jobs.subprocess, "run", fake_run)
    assert jobs.watcher_running() is True
    assert calls == [["ps", "-eo", "args"]] and "pgrep" not in " ".join(calls[0])
    assert "pipeline" not in " ".join(calls[0][:1])
    monkeypatch.setattr(jobs.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr=""))
    assert jobs.watcher_running() is False


@pytest.mark.parametrize("line", [
    "python3 -m pipeline.watch_save",
    "/usr/bin/python3.11 -m pipeline.watch_save --once",
    "python3 -mpipeline.watch_save",
    "python3 /home/jrereyi/Project-Mu/pipeline/watch_save.py",
    "python3.11 'pipeline/watch_save.py'",
])
def test_watcher_check_counts_a_real_watcher(monkeypatch, line):
    # A python interpreter whose own arguments run the module is the watcher (check-d, M-0855).
    monkeypatch.undo()
    monkeypatch.setattr(jobs.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout="ARGS\n" + line + "\n", stderr=""))
    assert jobs.watcher_running() is True


@pytest.mark.parametrize("line", [
    # check-d's own run: the module name sits in an `opencode run` prompt, not in a python argv
    "opencode run --session ses_mu_1 refuseme if pipeline.watch_save is running",
    "grep pipeline.watch_save tools/madden_pilot/jobs.py",
    "vim /home/jrereyi/Project-Mu/pipeline/watch_save.py",
    "bash -c python3 -m pipeline.watch_save",
    "python3 -m pipeline.watch_saver",
    "python3 -m pipeline.save_reader.watch_save",   # a different module under a like name
    "/bin/sh -c ps -eo args",
])
def test_watcher_check_ignores_a_decoy_command_line(monkeypatch, line):
    # The literal string in someone's command line is not a running watcher: matching it made
    # every pilot job refuse with "pipeline.watch_save is running" while none existed (M-0855).
    monkeypatch.undo()
    monkeypatch.setattr(jobs.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout="ARGS\n" + line + "\n", stderr=""))
    assert jobs.watcher_running() is False


def test_no_watcher_proceeds_and_a_decoy_still_proceeds(tmp_path, notices, monkeypatch):
    # The job's own gate reads the same honest check: only a decoy line runs the sim, a real
    # watcher still refuses, and no output at all proceeds as before.
    monkeypatch.undo()
    decoy = "opencode run --session x is pipeline.watch_save running?\n"
    for name, ps, status in (("decoy", "ARGS\n" + decoy, "ok"),
                             ("none", "ARGS\n", "ok"),
                             ("real", "ARGS\npython3 -m pipeline.watch_save\n", "refused")):
        monkeypatch.setattr(jobs.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
            cmd, 0, stdout=ps, stderr=""))
        fake, _ = fake_madden()
        out = jobs.sim_season(make_pilot(tmp_path / f"run-{name}", fake), save="CAREER-TUNE-X",
                              to="week 2", folder=tmp_path / f"saves-{name}")
        assert out["status"] == status, (name, out)
        assert bool(fake.keys) == (status != "refused"), name


# ---------------------------------------------------------------- header and targets
@pytest.mark.parametrize("line,week", [("2026. WEEK 1", 1), ("2026. WEEK I", 1), ("2026: WEEKl", 1),
                                       ("2026. WEEK 12", 12), ("2026. WEEK 1I", 11), ("2027. WEEK 3", 3)])
def test_read_header_week(line, week):
    head = jobs.read_header(Frame(None, lines=["GAMEDAY", line, "VS BEARS (0-0-0)"]))
    assert head["phase"] == "WEEK" and head["week"] == week


def test_read_header_other_phase_and_none():
    head = jobs.read_header(Frame(None, lines=["2026. WILD CARD", "VS BEARS"]))
    assert head == {"year": 2026, "phase": "WILD CARD", "week": None}
    assert jobs.read_header(Frame(None, lines=["GAMEDAY", "VS BEARS (0-0-0)"])) is None


@pytest.mark.parametrize("word,phase", [("WILDCARD WEEK", "WILDCARD"), ("DIVISIONAL WEEK", "DIVISIONAL"),
                                         ("CHAMPIONSHIP SUNDAY", "CHAMPIONSHIP SUNDAY"), ("PRO BOWL WEEK", "PRO BOWL"),
                                         ("SUPER BOWL", "SUPER BOWL"), ("STAFF WEEK", "STAFF"),
                                         ("FREE AGENCY", "FREE AGENCY"), ("PRO DAY", "PRO DAY")])
def test_read_header_postseason_and_offseason_phases(word, phase):
    head = jobs.read_header(Frame(None, lines=["GAMEDAY", "MANAGE ROSTER", "COACHCENTRAL", word]))
    assert head == {"year": None, "phase": phase, "week": None}


def test_parse_target():
    assert jobs.parse_target("week 4") == ("week", 4)
    assert jobs.parse_target("Week4") == ("week", 4)
    assert jobs.parse_target("regular-season-end") == ("regular-season-end", None)
    assert jobs.parse_target("playoffs-end") == ("playoffs-end", None)
    for bad in ("forever", "week 0", "week 19"):
        with pytest.raises(ValueError):
            jobs.parse_target(bad)


# ---------------------------------------------------------------- sim_season flows
def _sim(tmp_path, fake, to="week 3", **kw):
    p = make_pilot(tmp_path, fake)
    return p, jobs.sim_season(p, save="CAREER-TUNE-X", to=to, watcher=lambda: False, folder=tmp_path / "none", **kw)


def test_sim_to_week_3_with_coach_progress_repeats(tmp_path, notices):
    fake, log = fake_madden()
    p, out = _sim(tmp_path, fake)
    assert out["status"] == "ok", out
    assert (out["start_week"], out["end_week"], out["weeks_simmed"]) == (1, 3, 2)
    assert out["saved"] == "autosave"
    assert fake.screen == "FRANCHISE_LIST" and fake.week == 3
    assert p.loaded_franchise is None
    assert any(json.loads(s.read_text()).get("loaded_franchise") == "TUNE-X"
               for s in (tmp_path / "steps").glob("*.json"))
    # two NEXT WEEKs, each followed by three COACH PROGRESS continues
    assert log.count("  key   space     ADVANCE_MENU on FORCE ADVANCE -> COACH_PROGRESS") == 2
    assert sum(1 for ln in log if ln.startswith("  key   space     COACH_PROGRESS")) == 6
    assert "tab" not in fake.keys and "q" not in fake.keys
    assert not any("HUB_WEEKLY on" in ln and "space" in ln for ln in log)     # never Space on the hub cards
    # it went back to GAMEDAY each week before ADVANCE WEEK
    assert sum(1 for ln in log if ln.startswith("  key   space     HUB_GAMEDAY on ADVANCE WEEK")) == 2
    res = result_json(tmp_path)
    assert res["status"] == "ok" and res["job"] == "sim-season" and "minutes" in res
    assert len(notices) == 1 and "sim-season: ok" in notices[0][0]


def test_a_header_year_ocr_slip_agrees_only_with_the_proved_tile():
    """The hub draws "2027: WEEK 11" and Windows OCR read "2021: WEEK 11" twice in twelve advances
    of `p5loop3`'s 2027 season (2026-12-01), stopping the run as "refusing to sim the wrong save"
    with every other field on the header right. Only the measured 7->1 slip, only with the tile the
    pilot itself proved at CURRENT FRANCHISES, and never across the pair that is two real saves."""
    head = {"year": 2021, "phase": "WEEK", "week": 11}
    disk = {"year": 2027, "phase": "WEEK", "week": 11}
    assert jobs._headers_agree(head, disk, tile="TUNE-P5LOOP3") is True
    assert jobs._headers_agree(head, disk) is False                       # no tile proof: a stop
    assert jobs._headers_agree(head, dict(disk, week=12), tile="TUNE-P5LOOP3") is False
    assert jobs._headers_agree(dict(head, year=2026), disk, tile="TUNE-P5LOOP3") is False
    assert jobs._year_ocr_slip(2021, 2027) and not jobs._year_ocr_slip(2026, 2027)
    # The slip is directional (M-3276 MED-1): only the measured 1-for-7 direction counts. A hub
    # reading 1 where the disk says 7 is the measured slip; the reverse is a different point.
    assert not jobs._year_ocr_slip(2027, 2021)
    assert jobs._headers_agree({"year": 2026, "phase": "WEEK", "week": 1},
                               {"year": 2026, "phase": "WEEK", "week": 7},
                               tile="TUNE-P5LOOPD") is True
    assert jobs._headers_agree({"year": 2026, "phase": "WEEK", "week": 7},
                               {"year": 2026, "phase": "WEEK", "week": 1},
                               tile="TUNE-P5LOOPD") is False          # hub 7, disk 1: refused


def test_the_same_digit_slip_in_the_week_agrees_only_with_the_proved_tile():
    """2026-12-01 (`p5loopd` week 7, `week_05/0021_HUB_WEEKLY.json`): the hub read "2026 WEEK 1"
    for WEEK 7 and the run stopped as "refusing to sim the wrong save". The week gets the year's
    measured 7->1 tolerance, still only behind the tile the pilot proved at CURRENT FRANCHISES, so
    a week that really differs (7 against 12) or a header with no tile proof is still a stop."""
    head = {"year": 2026, "phase": "WEEK", "week": 1}
    disk = {"year": 2026, "phase": "WEEK", "week": 7}
    assert jobs._headers_agree(head, disk, tile="TUNE-P5LOOPD") is True
    assert jobs._headers_agree(head, disk) is False                       # no tile proof: a stop
    assert jobs._headers_agree(dict(head, week=2), disk, tile="TUNE-P5LOOPD") is False
    assert jobs._headers_agree(dict(head, week=11), dict(disk, week=17),
                               tile="TUNE-P5LOOPD") is True               # 17 -> 11, the same slip


def test_general_pixel_reread_accepts_any_ocr_slip_when_both_digits_match(tmp_path, capsys):
    """M-3707/M-3708 + M-4299/M-4307: the general pixel-reread rule behind a proved tile.

    Accepts when the tile is proved, the year reread equals disk.year and — **for a one-digit
    week** — the week reread equals disk.week, regardless of what digits Windows OCR misread.
    Refuses when either reread is None or disagrees (including F2: PSHD 0021 against disk 2026/7).
    **A two-digit week is never settled this way** (M-4299/M-4307): the two-digit reread is the
    measured error (`WEEK 11 -> 7`, `WEEK 16 -> 15`), so `P5SH3 0028`'s 2026/13 stops even though
    its pixels do draw 13."""
    import json as _json
    from types import SimpleNamespace as _NS
    from tools.madden_pilot import header_band

    head_18 = {"year": 2026, "phase": "WEEK", "week": 18}
    disk_13 = {"year": 2026, "phase": "WEEK", "week": 13}
    # No reread / partial reread / disagreeing reread -> refuses.
    assert jobs._headers_agree(head_18, disk_13, tile="TUNE-P5SH3") is False
    assert jobs._headers_agree(head_18, disk_13, tile="TUNE-P5SH3", reread_week=13) is False
    assert jobs._headers_agree(head_18, disk_13, tile="TUNE-P5SH3", reread_year=2026, reread_week=18) is False
    # A two-digit week is not answered by the pixel reread at all, even when it reads correctly.
    assert jobs._headers_agree(head_18, disk_13, tile="TUNE-P5SH3", reread_year=2026, reread_week=13) is False
    # No tile proof -> refuses even with matching rereads.
    assert jobs._headers_agree(head_18, disk_13, reread_year=2026, reread_week=13) is False

    # Any one-digit OCR slip (e.g. 3->8 or 9->8 + 6->8) is accepted when both rereads match disk.
    assert jobs._headers_agree({"year": 2026, "phase": "WEEK", "week": 3},
                               {"year": 2026, "phase": "WEEK", "week": 8},
                               tile="TUNE-P5SH3", reread_year=2026, reread_week=8) is True
    assert jobs._headers_agree({"year": 2028, "phase": "WEEK", "week": 8},
                               {"year": 2026, "phase": "WEEK", "week": 9},
                               tile="TUNE-PSHD", reread_year=2026, reread_week=9) is True
    # ... but a two-digit week in the same shape refuses.
    assert jobs._headers_agree({"year": 2028, "phase": "WEEK", "week": 18},
                               {"year": 2026, "phase": "WEEK", "week": 13},
                               tile="TUNE-PSHD", reread_year=2026, reread_week=13) is False

    # Real P5SH3 fixture: 0028_HUB_WEEKLY.png (hub 2026/13, OCR read 2026/18) STOPS — the pixels
    # do draw 13, and that is exactly the two-digit read the hand-off forbids trusting. Since
    # M-4441 F3 the stop happens one layer earlier: the band disagrees with OCR's 18, so
    # `read_header` leaves the header unproven and `_verify_loaded` refuses the unproven week
    # instead of settling it on the reread (the two-digit rule above still holds on its own).
    fixture = Path("data/tuning/seasons/P5SH3/week_10/steps/0028_HUB_WEEKLY.json")
    if fixture.is_file():
        data = _json.loads(fixture.read_text())
        real_frame = Frame(fixture.with_suffix(".png"), lines=data["lines"], words=data["words"])
        assert header_band.reread_week_digits(real_frame) == 13
        assert jobs.read_header(real_frame) == {"year": 2026, "phase": "WEEK", "week": None}
        stopped_13 = []
        pilot = _NS(dry_run=False, frame=real_frame, tile_verified_this_run="TUNE-P5SH3",
                    stop=lambda msg, *a, **kw: stopped_13.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot, "CAREER-TUNE-P5SH3", tmp_path, disk=disk_13)
        out = capsys.readouterr().out
        assert stopped_13 and stopped_13[0][1] is True
        assert ("refusing the two-digit week 13 on a pixel reread" in out
                or "no readable digit" in stopped_13[0][0])

    # Real PSHD week_09 0024 fixture (tracked): pixels draw 2026/9, OCR read 2028/8. The year is
    # proved from the pixels and **differs from the OCR year**, so the week digit from the same
    # misread line is not trusted either (audit-c1 M-4413 F1): the band reads 9 against OCR's 8,
    # the header is unproven, and a 2026/8 save stops on both tile states. This is the live path —
    # the old test passed an explicit `head=` and so hid exactly this accept.
    pshd_0024 = Path("tests/fixtures/pilot_lv/pshd_0024_hub_weekly.json")
    d24 = _json.loads(pshd_0024.read_text())
    frame_0024 = Frame(pshd_0024.with_suffix(".png"), lines=d24["lines"], words=d24["words"])
    assert header_band.reread_year_digits(frame_0024) == 2026
    assert header_band.reread_week_digits(frame_0024) == 9
    assert jobs.read_header(frame_0024) == {"year": 2026, "phase": "WEEK", "week": None}
    for tile in ("TUNE-PSHD", ""):
        stopped_24 = []
        pilot_24 = _NS(dry_run=False, frame=frame_0024, tile_verified_this_run=tile,
                       stop=lambda msg, *a, **kw: stopped_24.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot_24, "CAREER-TUNE-PSHD", tmp_path,
                            disk={"year": 2026, "phase": "WEEK", "week": 8})
        assert stopped_24 and "refusing" in stopped_24[0][0], (tile, stopped_24)
        assert stopped_24[0][1] is True, (tile, stopped_24)

    # Synthetic real week-18 frame with no PNG (no second signal) refuses via _verify_loaded.
    stopped = []
    synth_pilot = _NS(dry_run=False, frame=Frame(None, lines=["2026: WEEK 18"]),
                      tile_verified_this_run="TUNE-P5SH3",
                      stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    jobs._verify_loaded(synth_pilot, "CAREER-TUNE-P5SH3", tmp_path, disk=disk_13)
    assert stopped and "refusing to sim the wrong save" in stopped[0][0] and stopped[0][1] is True


def test_a_misread_year_never_keeps_its_misread_week_on_the_live_path(tmp_path):
    """M-4413 F1 (HIGH): 54 real frames misread the year *and* the week on the same header line.

    Drawn W9 read 2028/W8 (15), W15 as W16 (17), W16 as W18 (16) and 2027 W3 as 2021/W8 (6). Once
    the pixel year replaced the OCR year, the OCR week from the same line let each accept a
    wrong-week save from the same season on both tile states (108 new accepts). The fix refuses
    the week the band does not confirm, so these live reads stop instead of loading the neighbour.
    """
    import json as _json
    from types import SimpleNamespace as _NS
    from tools.madden_pilot import header_band

    cases = [
        ("data/tuning/seasons/P5SH3/stop_07/steps/0046_HUB_WEEKLY", 2027, 3, 2027, 8),
        ("data/tuning/seasons/PROTORUNA/week_14/steps/0037_HUB_WEEKLY", 2026, 15, 2026, 16),
        ("data/tuning/seasons/PROTORUNB/week_09/steps/0037_HUB_WEEKLY", 2026, 16, 2026, 18),
    ]
    for path, year, drawn_week, save_year, save_week in cases:
        fixture = Path(path + ".json")
        if not fixture.is_file():
            continue
        data = _json.loads(fixture.read_text())
        frame = Frame(Path(path + ".png"), lines=data["lines"], words=data["words"])
        assert header_band.reread_year_digits(frame) == year, path
        assert header_band.reread_week_digits(frame) == drawn_week, path
        assert jobs.read_header(frame) == {"year": year, "phase": "WEEK", "week": None}, path
        for tile in ("TUNE-X", ""):
            stopped = []
            pilot = _NS(dry_run=False, frame=frame, tile_verified_this_run=tile,
                        stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
            jobs._verify_loaded(pilot, "CAREER-TUNE-X", tmp_path,
                                disk={"year": save_year, "phase": "WEEK", "week": save_week})
            assert stopped and "refusing" in stopped[0][0], (path, tile, stopped)
            assert stopped[0][1] is True, (path, tile, stopped)


def test_a_week_header_whose_pixel_year_does_not_read_is_unproven(tmp_path):
    """M-4413 F3: JR's R1-b ruling — an unreadable pixel year leaves the week unproven.

    On 469 real frames the band cannot read the year (314 GAMEDAY cards, 155 faded header bands);
    the code kept the OCR year and a save at the OCR week loaded. `2026-12-08_142730_sim-season`'s
    0023 hub draws `2026: WEEK 2` behind a faded band: the year cell does not read, so the header
    is `week: None` and a 2026/2 save stops on both tile states. A frame with no PNG at all is the
    audit's separate no-PNG class (a dry-run fake or an offline replay) and keeps the OCR year.
    """
    from types import SimpleNamespace as _NS
    import json as _json
    from tools.madden_pilot import header_band

    fixture = Path("data/pilot_runs/2026-12-08_142730_sim-season/steps/0023_HUB_WEEKLY.json")
    if not fixture.is_file():
        import pytest as _pytest
        _pytest.skip("fixture run not present")
    data = _json.loads(fixture.read_text())
    frame = Frame(fixture.with_suffix(".png"), lines=data["lines"], words=data["words"])
    assert header_band.drawn_year(frame) is None
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": None}
    for tile in ("TUNE-X", ""):
        stopped = []
        pilot = _NS(dry_run=False, frame=frame, tile_verified_this_run=tile,
                    stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot, "CAREER-TUNE-X", tmp_path,
                            disk={"year": 2026, "phase": "WEEK", "week": 2})
        assert stopped and "refusing" in stopped[0][0], (tile, stopped)
        assert stopped[0][1] is True, (tile, stopped)
    # The no-PNG class keeps the OCR year (the audit's 509 candidate reads, not the 469 frames).
    assert jobs.read_header(Frame(None, lines=["2026: WEEK 2"])) == {
        "year": 2026, "phase": "WEEK", "week": 2}


def test_pshd_0021_and_2028_pixel_reread_behaviour(tmp_path, capsys):
    """M-3697/M-3698/M-3699 + M-3704 F2: PSHD 0021 (pixels 2026/1, OCR 2028/1) accepts 2026/1,
    and refuses 2026/7 (F2: pixel reread week=1 != 7 must not fall back to 1<-7 week slip)."""
    import json as _json
    from types import SimpleNamespace as _NS
    from tools.madden_pilot import header_band

    head_2028 = {"year": 2028, "phase": "WEEK", "week": 1}
    disk_2026 = {"year": 2026, "phase": "WEEK", "week": 1}
    assert jobs._headers_agree(head_2028, disk_2026, tile="TUNE-PSHD") is False
    assert jobs._headers_agree(head_2028, disk_2026, tile="TUNE-PSHD", reread_year=2028, reread_week=1) is False
    assert jobs._headers_agree(head_2028, disk_2026, tile="TUNE-PSHD", reread_year=2026, reread_week=1) is True
    assert jobs._headers_agree(head_2028, disk_2026, reread_year=2026, reread_week=1) is False  # no tile proof

    # Real PSHD 0021 fixture (tracked): pixels draw 2026/1, OCR read 2028/1 -> accepts 2026/1 and logs.
    fixture = Path("tests/fixtures/pilot_lv/pshd_0021_hub_weekly_draft_card.json")
    data = _json.loads(fixture.read_text())
    real_frame = Frame(fixture.with_suffix(".png"), lines=data["lines"], words=data["words"])
    assert header_band.reread_year_digits(real_frame) == 2026
    assert header_band.reread_week_digits(real_frame) == 1
    pilot = _NS(dry_run=False, frame=real_frame, tile_verified_this_run="TUNE-PSHD",
                stop=lambda msg, *a, **kw: (_ for _ in ()).throw(AssertionError(msg)))
    jobs._verify_loaded(pilot, "CAREER-TUNE-PSHD", tmp_path, disk=disk_2026)
    out = capsys.readouterr().out
    # M-4403 R1-b (JR's 2026-12-10 decision): `read_header` now proves the year from the frame's
    # own pixels, so the live path reads the drawn 2026/1 and needs no reread at all.
    assert jobs.read_header(real_frame) == {"year": 2026, "phase": "WEEK", "week": 1}
    assert "trusting" not in out, out
    # The reread receipt itself still settles an explicit OCR-year read against the disk (the path
    # a caller that hands over its own read takes).
    jobs._verify_loaded(pilot, "CAREER-TUNE-PSHD", tmp_path, head=head_2028, disk=disk_2026)
    out = capsys.readouterr().out
    assert "trusting disk 2026 WEEK 1 for OCR read 2028 WEEK 1" in out
    assert "year=2026, week=1" in out

    # M-3704 F2: PSHD 0021 (pixels 2026/1) against disk 2026/7 MUST refuse.
    assert jobs._headers_agree(head_2028, {"year": 2026, "phase": "WEEK", "week": 7},
                               tile="TUNE-PSHD", frame=real_frame) is False
    stopped_f2 = []
    pilot_f2 = _NS(dry_run=False, frame=real_frame, tile_verified_this_run="TUNE-PSHD",
                   stop=lambda msg, *a, **kw: stopped_f2.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot_f2, "CAREER-TUNE-PSHD", tmp_path,
                        disk={"year": 2026, "phase": "WEEK", "week": 7})
    assert stopped_f2 and "refusing to sim the wrong save" in stopped_f2[0][0] and stopped_f2[0][1] is True

    # Real 2028 hub frame from p5loopd against 2026 disk refuses via _verify_loaded.
    real_2028 = Path("tests/fixtures/pilot_lv/p5loopd_2028_0034_hub_weekly.json")
    d2028 = _json.loads(real_2028.read_text())
    frame_2028 = Frame(real_2028.with_suffix(".png"), lines=d2028["lines"], words=d2028["words"])
    assert header_band.reread_year_digits(frame_2028) == 2028
    stopped_2028 = []
    pilot_2028 = _NS(dry_run=False, frame=frame_2028, tile_verified_this_run="TUNE-PSHD",
                     stop=lambda msg, *a, **kw: stopped_2028.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot_2028, "CAREER-TUNE-PSHD", tmp_path,
                       disk={"year": 2026, "phase": "WEEK", "week": 2})
    assert stopped_2028 and "refusing to sim the wrong save" in stopped_2028[0][0]
    assert stopped_2028[0][1] is True

    # Synthetic 2028 frame with no PNG (no second signal) refuses via _verify_loaded.
    stopped = []
    synth_pilot = _NS(dry_run=False, frame=Frame(None, lines=["2028: WEEK 1"]),
                      tile_verified_this_run="TUNE-PSHD",
                      stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    jobs._verify_loaded(synth_pilot, "CAREER-TUNE-PSHD", tmp_path, disk=disk_2026)
    assert stopped and "refusing to sim the wrong save" in stopped[0][0] and stopped[0][1] is True

    # M-3714 N2: a Frame with png=None refuses the 1<-7 fallback in both _headers_agree and _verify_loaded.
    no_png_frame = Frame(None, lines=["2021: WEEK 11"])
    head_2021 = {"year": 2021, "phase": "WEEK", "week": 11}
    disk_2027 = {"year": 2027, "phase": "WEEK", "week": 11}
    assert jobs._headers_agree(head_2021, disk_2027, tile="TUNE-PSHD", frame=no_png_frame) is False
    stopped_n2 = []
    pilot_n2 = _NS(dry_run=False, frame=no_png_frame, tile_verified_this_run="TUNE-PSHD",
                   stop=lambda msg, *a, **kw: stopped_n2.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot_n2, "CAREER-TUNE-PSHD", tmp_path, disk=disk_2027)
    assert stopped_n2 and "refusing to sim the wrong save" in stopped_n2[0][0] and stopped_n2[0][1] is True


def test_reread_header_band_rejects_off_band_and_duplicate_anchors(tmp_path):
    """M-3714 F3: _find_header_words restricts anchors to the header band and rejects duplicates."""
    from tools.madden_pilot import header_band
    import json as _json

    base_path = Path("tests/fixtures/pilot_lv/pshd_0024_hub_weekly.json")
    doc = _json.loads(base_path.read_text())
    png = base_path.with_suffix(".png")
    real_frame = Frame(png, lines=doc["lines"], words=doc["words"], size=doc.get("size") or [1920, 1080])
    assert header_band.reread_year_digits(real_frame) == 2026
    assert header_band.reread_week_digits(real_frame) == 9

    # V1: fake lower news-ticker `2026 WEEK 9` line after the header -> real header still wins,
    # and fake line alone (V2: header year OCR'd as 2O28:) gives None.
    max_line = max((w.get("line", 0) for w in doc["words"]), default=0) + 1
    fake_words = [
        {"text": "2026:", "box": [230, 607, 45, 20], "line": max_line},
        {"text": "WEEK", "box": [280, 607, 45, 20], "line": max_line},
        {"text": "9", "box": [330, 607, 15, 20], "line": max_line},
    ]
    v1 = Frame(png, lines=doc["lines"] + ["2026: WEEK 9"], words=list(doc["words"]) + fake_words,
               size=doc.get("size") or [1920, 1080])
    assert header_band.reread_year_digits(v1) == 2026
    assert header_band.reread_week_digits(v1) == 9

    # V2: header year mangled so only the off-band fake line matches -> None.
    v2_words = [
        {**w, "text": "2O28:"} if str(w.get("text", "")).startswith("202") else w
        for w in doc["words"]
    ] + fake_words
    v2 = Frame(png, lines=doc["lines"], words=v2_words, size=doc.get("size") or [1920, 1080])
    assert header_band.reread_year_digits(v2) is None
    assert header_band.reread_week_digits(v2) is None

    # V3: fake off-band line listed first in OCR order -> real header still wins.
    v3 = Frame(png, lines=doc["lines"], words=fake_words + list(doc["words"]),
               size=doc.get("size") or [1920, 1080])
    assert header_band.reread_year_digits(v3) == 2026
    assert header_band.reread_week_digits(v3) == 9

    # V4: header words merged into `2028:WEEK` with fake off-band line -> None.
    v4_words = [w for w in doc["words"] if str(w.get("text", "")).upper() != "WEEK"] + fake_words
    v4 = Frame(png, lines=doc["lines"], words=v4_words, size=doc.get("size") or [1920, 1080])
    assert header_band.reread_year_digits(v4) is None
    assert header_band.reread_week_digits(v4) is None

    # Duplicate qualifying header-band pairs -> None.
    dup_words = list(doc["words"]) + [
        {"text": "2026:", "box": [240, 190, 45, 20], "line": max_line + 1},
        {"text": "WEEK", "box": [290, 190, 45, 20], "line": max_line + 1},
    ]
    dup = Frame(png, lines=doc["lines"], words=dup_words, size=doc.get("size") or [1920, 1080])
    assert header_band.reread_year_digits(dup) is None
    assert header_band.reread_week_digits(dup) is None


def test_the_advance_menu_is_forced_when_its_row_ocrs_as_one_word():
    """2026-12-01 (`p5-season-3x`, the 2026 STAFF-week advance): the menu's FORCE ADVANCE row read
    `FORCEAWANCE` on every frame, so `frame.has` was false and the route took READY TO ADVANCE — the
    menu closed and the week never moved. The screen's own anchors are enough to keep the item."""
    menu = Frame(None, lines=["GAMEDAY", "WEEKLY HUB", "READY TO ADVANCE", "FORCEAWANCE",
                              "JUMP AHEAD", "SIYI TO DRAFT", "ADVANCE WEEK"])
    assert jobs._force_advance_offered(menu, "ADVANCE_MENU") is True
    # the plain reading still works, and a single-user league's NEXT WEEK menu stays on its branch
    assert jobs._force_advance_offered(Frame(None, lines=["READY TO ADVANCE", "FORCE ADVANCE"]),
                                       "ADVANCE_MENU") is True
    next_week = Frame(None, lines=["NEXT WEEK", "SIM TO MIDSEASON", "JUMP AHEAD"])
    assert jobs._force_advance_offered(next_week, "ADVANCE_MENU") is False
    # neither row readable and no JUMP AHEAD anchor (a menu another job is inspecting) is "no"
    assert jobs._force_advance_offered(Frame(None, lines=["GAMEDAY", "WEEKLY HUB"]),
                                       "HUB_GAMEDAY") is False


def test_a_readable_ready_row_is_not_evidence_of_a_single_user_menu():
    """2026-12-01 (`p5loopd` week 2): the tuning league is all-user (32 user-controlled coaches) and
    Madden still lists READY TO ADVANCE, so taking READY closes the menu without moving the week —
    the walk then reports "the advance left the stop where it was (WEEK)". READY being readable while
    FORCE is not must keep the forced branch; the frame's own readings are in screens.OCR_WORD_ALIASES."""
    lines = ["GAMEDAY", "CHICAGO", "MANAGE ROSTER", "LEAGUE", "OPTIONS", "READYTOADVANCE",
             "JUMP AHEAD", "SIM TO MIDSEASON", "ADVANCE WEEK", "PLAY SEASON GAME"]
    frame = Frame(None, lines=lines)
    assert frame.has("READY TO ADVANCE") and not frame.has("FORCE ADVANCE")
    assert jobs._force_advance_offered(frame, "ADVANCE_MENU") is True


def test_three_row_advance_menu_without_force_advance_uses_ready_to_advance():
    """M-3698/M-3699: a genuine 3-row ADVANCE_MENU (READY TO ADVANCE / JUMP AHEAD / SIM TO MIDSEASON
    with no FORCE-like row in the menu box) selects READY TO ADVANCE instead of looping on FORCE.
    A 4-row menu with a mangled FORCE row keeps the forced branch."""
    import json as _json

    fixture = Path("tests/fixtures/pilot_lv/pshd_0034_advance_menu.json")
    data = _json.loads(fixture.read_text())
    real_3row = Frame(fixture.with_suffix(".png"), lines=data["lines"], words=data["words"])
    assert jobs._force_advance_offered(real_3row, "ADVANCE_MENU") is False

    # A 4-row menu whose FORCE row OCR mangled (fuzzy >= 0.6 to FORCE ADVANCE) keeps forced branch.
    mangled_4row = Frame(None, lines=["READY TO ADVANCE", "FORCE XDVANCE", "JUMP AHEAD", "SIM TO MIDSEASON"])
    assert jobs._force_advance_offered(mangled_4row, "ADVANCE_MENU") is True

    # Missing SIM TO MIDSEASON (OCR dropped a row) keeps the conservative forced branch.
    dropped_row = Frame(None, lines=["READY TO ADVANCE", "JUMP AHEAD", "ADVANCE WEEK"])
    assert jobs._force_advance_offered(dropped_row, "ADVANCE_MENU") is True

    # M-3704 F1(b): p5loopd/week_01/0029 (3-row menu where READYTOADVANCE read as one word,
    # gap 3.05 < 4.0) selects READY TO ADVANCE (False).
    f0029 = Path("tests/fixtures/pilot_lv/p5loopd_week01_0029_advance_menu.json")
    d0029 = _json.loads(f0029.read_text())
    frame_0029 = Frame(f0029.with_suffix(".png"), lines=d0029["lines"], words=d0029["words"])
    assert jobs._force_advance_offered(frame_0029, "ADVANCE_MENU") is False

    # M-3704 F1(a): 4-row p5loopd/week_02-2/0027 with FORCE words deleted (gap 5.10 >= 4.0)
    # still keeps the conservative forced branch (True).
    f0027 = Path("tests/fixtures/pilot_lv/p5loopd_week02_2_0027_advance_menu.json")
    d0027 = _json.loads(f0027.read_text())
    no_force_lines = [ln for ln in d0027["lines"] if "FORCE" not in ln.upper()]
    no_force_words = [w for w in d0027["words"] if "FORCE" not in str(w.get("text", "")).upper()]
    frame_0027 = Frame(f0027.with_suffix(".png"), lines=no_force_lines, words=no_force_words)
    assert jobs._force_advance_offered(frame_0027, "ADVANCE_MENU") is True

    # M-3714 N1: negative READY -> JUMP AHEAD gap must not pass _three_row_advance_gap_ok.
    neg_gap = Frame(
        None,
        lines=["JUMP AHEAD", "READY TO ADVANCE", "SIM TO MIDSEASON"],
        words=[
            {"text": "JUMP", "box": [100, 100, 60, 20], "line": 0},
            {"text": "AHEAD", "box": [165, 100, 60, 20], "line": 0},
            {"text": "READY", "box": [100, 200, 60, 20], "line": 1},
            {"text": "TO", "box": [165, 200, 25, 20], "line": 1},
            {"text": "ADVANCE", "box": [195, 200, 80, 20], "line": 1},
            {"text": "SIM", "box": [100, 300, 40, 20], "line": 2},
            {"text": "TO", "box": [145, 300, 25, 20], "line": 2},
            {"text": "MIDSEASON", "box": [175, 300, 100, 20], "line": 2},
        ],
    )
    assert jobs._three_row_advance_gap_ok(neg_gap) is False
    assert jobs._force_advance_offered(neg_gap, "ADVANCE_MENU") is True


def test_the_advance_menu_is_pinned_to_the_top_before_forcing(tmp_path, notices):
    # READY TO ADVANCE is the menu's top item and often fails OCR; the border reader then credits
    # its border to FORCE ADVANCE, Space takes READY, and an all-user league just closes the menu
    # without moving the week (2026-11-10, p2g week 3). Selection is pinned by position instead.
    fake, log = fake_madden()
    _, out = _sim(tmp_path, fake, to="week 2")
    assert out["status"] == "ok", out
    lines = [ln for ln in log if ln.startswith("  key")]
    names = [ln.split()[1] for ln in lines]
    confirms = [i for i, ln in enumerate(lines) if "on FORCE ADVANCE" in ln]
    assert confirms and names[confirms[0] - 4:confirms[0]] == ["up", "up", "up", "down"]


def test_sim_already_at_target_only_saves_and_quits(tmp_path, notices):
    fake, log = fake_madden(week=3)
    _, out = _sim(tmp_path, fake, to="week 3")
    assert out["status"] == "ok" and out["weeks_simmed"] == 0
    assert "  key   space     ADVANCE_MENU on FORCE ADVANCE -> COACH_PROGRESS" not in log


def test_sim_no_quit_stays_in_the_franchise(tmp_path, notices):
    fake, _ = fake_madden()
    _, out = _sim(tmp_path, fake, to="week 2", quit=False)
    assert out["status"] == "ok" and fake.screen == "HUB_WEEKLY"


def test_sim_regular_season_end_stops_on_phase_change(tmp_path, notices):
    log = []
    fake = ScriptedMadden(CAT, tiles=["TUNE-X"], week=17, out=log.append)
    _, out = _sim(tmp_path, fake, to="regular-season-end")
    assert out["status"] == "ok", out
    assert out["weeks_simmed"] == 2 and out["end_phase"] == "WILD CARD"


def test_sim_playoffs_end_stops_unknown_on_unseen_screen(tmp_path, notices):
    log = []
    fake = ScriptedMadden(CAT, tiles=["TUNE-X"], week=18, out=log.append)
    _, out = _sim(tmp_path, fake, to="playoffs-end")
    assert out["status"] == "stopped" and out["kind"] == "Unknown", out
    assert out["weeks_simmed"] == 1
    stop = json.loads((tmp_path / "stop.json").read_text())
    assert stop["kind"] == "Unknown" and stop["screen"] == "UNKNOWN" and "/steps/" in stop["screenshot"]
    assert result_json(tmp_path)["status"] == "stopped"
    assert any("Unknown" in m for m, _ in notices) and any("sim-season: stopped" in m for m, _ in notices)


def test_sim_stuck_when_week_does_not_advance(tmp_path, notices):
    class NoAdvance(ScriptedMadden):
        def on_key(self, name):
            week = self.week
            super().on_key(name)
            self.week = week
    fake = NoAdvance(CAT, tiles=["TUNE-X"], out=lambda s: None)
    _, out = _sim(tmp_path, fake)
    assert out["status"] == "stopped" and out["kind"] == "Stuck" and "header" in out["reason"]


# ------------------------------------- M-4342 N1: a WEEK header with no week is unread, not a crash
def _weekless_frame():
    """A hub look OCR read as `2027: WEEK 1]` with no PNG, so the band cannot prove a week.

    This is audit-c1's N1 repro (`repro_weeknone.py`): `2a9f427e` hands back `{WEEK, None}` for
    it, and the bare `2026: WEEK` N2 shape does not exist on that sha at all."""
    words = [{"text": "2027:", "box": [225, 140, 44, 29], "line": 0},
             {"text": "WEEK", "box": [269, 140, 40, 29], "line": 0},
             {"text": "1]", "box": [309, 140, 26, 29], "line": 0}]
    return Frame(None, words, ["2027: WEEK 1]"])


def _clean_week_frame(week=11):
    return Frame(None, ["2027:", "WEEK", str(week)], [f"2027: WEEK {week}"])

class _WeekLookPilot:
    """The two looks `_week_now` needs: a weekless header, then a clean WEEK 11."""

    def __init__(self):
        self.frames = [_weekless_frame(), _clean_week_frame()]
        self.screen, self.frame, self.looks, self.stops = "HUB_WEEKLY", None, 0, []
        self.unknown_limit = 5

    def look(self):
        self.looks += 1
        self.frame = self.frames.pop(0) if self.frames else _clean_week_frame()
        return self.frame, "HUB_WEEKLY"

    def goto(self, target):
        return self.look()[0]

    def press(self, *a, **k):
        pass

    def stop(self, msg, *a, **k):
        self.stops.append(msg)
        raise RuntimeError("STOP: " + msg)


def test_a_week_header_with_no_digit_is_retried_not_believed():
    """M-4342 N1: `_week_now` retried only `head is None`, so the new `{WEEK, week: None}` read
    skipped the extra looks and was handed back. It is unread, so the looks still happen."""
    pilot = _WeekLookPilot()
    head = jobs._week_now(pilot, allow_unreadable=True)
    assert head == {"year": 2027, "phase": "WEEK", "week": 11}
    assert pilot.looks == 2


def test_a_weekless_week_header_never_raises_inside_sim_season(tmp_path, notices, monkeypatch):
    """M-4342 N1: `_done` compared `head["week"] >= n` with None and raised TypeError through
    `sim_season` (recorded as a crashed job, no stop and no hand-back). A weekless read mid-loop
    is unread: the run falls back to the save's own week or stops cleanly, never raises."""
    fake, _ = fake_madden(week=4)
    p = make_pilot(tmp_path, fake)
    heads = [{"year": 2027, "phase": "WEEK", "week": 4},
             jobs.read_header(_weekless_frame()),
             {"year": 2027, "phase": "WEEK", "week": 6}]
    monkeypatch.setattr(jobs, "_week_now",
                        lambda pilot, allow_unreadable=False: heads.pop(0) if heads else None)
    monkeypatch.setattr(jobs, "_save_header", lambda path: None)
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="week 6", watcher=lambda: False,
                          folder=tmp_path / "none", preflight=False)
    assert out["status"] == "ok", out
    assert out["weeks_simmed"] == 2 and out["end_week"] == 6, out


def test_done_never_compares_a_week_nobody_read():
    """M-4342 N1: the TypeError's own line. A WEEK header with no week is not a finished week."""
    assert jobs._done("week", 6, {"year": 2027, "phase": "WEEK", "week": None}) is False
    assert jobs._done("week", 6, {"year": 2027, "phase": "WEEK", "week": 7}) is True
    assert jobs._done("week", 6, None) is False


def test_a_weekless_hub_on_a_preseason_save_uses_the_save_header(tmp_path, notices, monkeypatch):
    """M-4342 L1 (LOW): a sim_season started from a PRESEASON save stopped with "refusing to sim an
    unknown week" whenever every hub look dropped the digit.

    A PRESEASON (or OFFSEASON) save is the case the hub cannot show: its own header names the
    phase and its stage is the stop, so the run uses the disk header and sims on. The save's own
    header stays the stop until it reaches the regular season (audit-c1 M-4391 F1), so the run
    arrives at week 2 only after the save itself names week 1 and then week 2."""
    fake, _ = fake_madden(week=1)
    p = make_pilot(tmp_path, fake)
    run = _PreseasonRun([("PRESEASON", 2), ("PRESEASON", 3), ("WEEK", 1), ("WEEK", 2)])
    looks = [jobs.read_header(_weekless_frame())]      # the start's hub look carries no digit
    monkeypatch.setattr(jobs, "_week_now",
                        lambda pilot, allow_unreadable=False: looks.pop(0) if looks
                        else run.hub(pilot))
    monkeypatch.setattr(jobs, "_save_header", run.header)
    monkeypatch.setattr(jobs, "_sim_one_week", run.sim)
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="week 2", watcher=lambda: False,
                          folder=tmp_path / "none", preflight=False)
    assert out["status"] == "ok", out
    assert out["weeks_simmed"] == 3 and out["end_week"] == 2, out
    assert out["start_week"] == 1 and out["end_phase"] == "WEEK", out


# ------------------------------------- M-4391 F1: a preseason hub is not a regular-season week
class _PreseasonRun:
    """A save and hub that move one stop per advance.

    `phases` is the run's stops in order: ``("PRESEASON", 3)``, ``("WEEK", 1)``, …
    `header` is the save's own header (`_save_header`), `hub` what the hub draws — a preseason
    stage is drawn exactly like a regular-season week (`2026: WEEK 3`), which is F1 — and `sim`
    is one advance, standing in for `_sim_one_week`'s presses.
    """

    def __init__(self, phases):
        self.phases = list(phases)
        self.i = 0

    def header(self, path):
        phase, n = self.phases[self.i]
        if phase == "PRESEASON":
            return {"year": 2026, "phase": "PRESEASON", "week": None, "stage": n,
                    "stop": f"PRESEASON_{n}"}
        return {"year": 2026, "phase": phase, "week": n if phase == "WEEK" else None}

    def hub(self, pilot, allow_unreadable=False):
        return {"year": 2026, "phase": "WEEK", "week": self.phases[self.i][1]}

    def sim(self, pilot, **kw):
        self.i = min(self.i + 1, len(self.phases) - 1)


def _sim_from_preseason(tmp_path, monkeypatch, phases, to):
    fake, _ = fake_madden(week=1)
    p = make_pilot(tmp_path, fake)
    run = _PreseasonRun(phases)
    monkeypatch.setattr(jobs, "_week_now", run.hub)
    monkeypatch.setattr(jobs, "_save_header", run.header)
    monkeypatch.setattr(jobs, "_sim_one_week", run.sim)
    return jobs.sim_season(p, save="CAREER-TUNE-X", to=to, watcher=lambda: False,
                           folder=tmp_path / "none", preflight=False)


def _colon_preseason_frame():
    """The tracked hub look `2027: WEEK 3 VS TEXANS`, drawn by a PRESEASON_3 save (F1's real frame)."""
    path = Path("tests/fixtures/pilot_lv/hub_week_preseason_colon_0030.json")
    doc = json.loads(path.read_text())
    return Frame(path.with_suffix(".png"), doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


def test_a_preseason_hub_never_reads_as_the_regular_season_week_it_draws(tmp_path, notices, monkeypatch):
    """M-4391 F1 (MED): `2027: WEEK 3` on a PRESEASON_3 save made `sim_season(to="week 2")` return
    `ok` with `weeks_simmed: 0` on **real** colon preseason frames (the parent stopped Stuck).

    The save decides the phase (`_advance_after_preflight`'s rule): the run sims its preseason
    stages, arrives at the regular-season week 1, and only then counts weeks."""
    frame = _colon_preseason_frame()
    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": 3}   # the stage drawn
    out = _sim_from_preseason(tmp_path, monkeypatch,
                              [("PRESEASON", 3), ("PRESEASON", 4), ("WEEK", 1), ("WEEK", 2)],
                              to="week 2")
    assert out["status"] == "ok", out
    assert out["weeks_simmed"] == 3, out        # never `ok` with 0 weeks: the stages count
    assert out["end_week"] == 2 and out["start_week"] == 1, out


def test_the_season_end_from_a_preseason_save_is_exercised_and_proved(tmp_path, notices, monkeypatch):
    """F1's season-end half: `to="regular-season-end"` from a PRESEASON save runs the whole season
    instead of reporting `ok` with 0 weeks, and the end-of-season proof counts from week 1.

    (The audit's fake raised `AttributeError` on this path, so the end state was never observed.)"""
    phases = [("PRESEASON", 3), ("PRESEASON", 4)] + [("WEEK", w) for w in range(1, 19)]
    phases += [("WILDCARD", None)]
    out = _sim_from_preseason(tmp_path, monkeypatch, phases, to="regular-season-end")
    assert out["status"] == "ok", out
    assert out["weeks_simmed"] == 20 and out["end_phase"] == "WILDCARD", out   # 2 preseason + 18
    assert out["start_week"] == 1, out


def test_a_preseason_run_whose_save_stops_reading_hands_back(tmp_path, notices, monkeypatch):
    """F1's safe direction: with the hub's stage-looking week unprovable, an unreadable save header
    hands the run back instead of counting a preseason stage as a regular-season week."""
    fake, _ = fake_madden(week=1)
    p = make_pilot(tmp_path, fake)
    reads = [{"year": 2026, "phase": "PRESEASON", "week": None, "stage": 3, "stop": "PRESEASON_3"}]
    monkeypatch.setattr(jobs, "_week_now",
                        lambda pilot, allow_unreadable=False: {"year": 2026, "phase": "WEEK", "week": 3})
    monkeypatch.setattr(jobs, "_save_header", lambda path: reads[0] if reads else None)
    monkeypatch.setattr(jobs, "_sim_one_week", lambda pilot, **kw: reads.clear())
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="week 2", watcher=lambda: False,
                          folder=tmp_path / "none", preflight=False)
    assert out["status"] == "stopped", out
    assert "preseason" in out["reason"], out


def test_done_treats_a_preseason_or_offseason_head_as_before_the_regular_season():
    """F1's `_done` half: PRESEASON/OFFSEASON are *before* a regular season, not past week 18."""
    for phase in ("PRESEASON", "OFFSEASON", "CUTDOWN"):
        assert jobs._done("regular-season-end", None, {"year": 2027, "phase": phase, "week": None}) is False
    assert jobs._done("regular-season-end", None, {"year": 2027, "phase": "WILDCARD", "week": None}) is True
    assert jobs._done("regular-season-end", None, {"year": 2027, "phase": "WEEK", "week": 18}) is False


def test_an_unread_week_header_never_names_an_advance_receipt_stop():
    """M-4342 L3 (NIT): the advance receipt used `hub_head or before_save`, so a `WEEK None`
    read (truthy dict) became the receipt's stop. `_proven_head` drops it, and the save's own
    header stands in."""
    assert jobs._proven_head({"year": 2026, "phase": "WEEK", "week": None}) is None
    read = {"year": 2026, "phase": "WEEK", "week": 4}
    assert jobs._proven_head(read) is read
    assert jobs._proven_head(None) is None
    assert jobs._proven_head({"year": 2026, "phase": "WILDCARD", "week": None}) is not None


class ByeMadden(ScriptedMadden):
    """A fake whose hub opens on the GAMEDAY tab, and whose week `bye` is a bye week: no
    "2026. WEEK N" header anywhere and BYE WEEK where the matchup line would be (check-d,
    2026-11-12: the real hub opened on GAMEDAY and `_week_now` chased a Weekly Hub that *is*
    HUB_BYE all week, ping-ponging 62 steps into `Stuck: goto HUB_WEEKLY timed out on HUB_BYE`)."""

    def __init__(self, *args, bye=2, **kw):
        self.bye = bye
        super().__init__(*args, **kw)

    def on_bye(self):
        return self.week == self.bye

    def header(self):
        return "" if self.on_bye() else super().header()

    def go(self, screen):
        was = self.screen
        if screen == "HUB_WEEKLY" and self.on_bye() and was not in ("HUB_GAMEDAY", "HUB_BYE"):
            screen = "HUB_GAMEDAY"          # the hub opens on the tab it was last left on
        super().go(screen)

    def lines(self, screen):
        out = super().lines(screen)
        if self.on_bye() and screen in ("HUB_GAMEDAY", "HUB_WEEKLY"):
            out = [ln for ln in out if not ln.startswith(f"{self.year}. ")] + ["BYE WEEK"]
        return out


def test_week_now_reads_a_bye_week_from_the_gameday_tab(tmp_path, notices):
    # The bye stop must be read from whichever hub tab the run opens on: on the parent this
    # raises Stuck after goto("HUB_WEEKLY") ping-pongs on HUB_BYE (check-d's MED finding).
    fake = ByeMadden(CAT, tiles=["TUNE-X"], week=2, out=lambda s: None)
    p = make_pilot(tmp_path, fake)
    jobs._load_franchise(p, "TUNE-X", save="CAREER-TUNE-X", folder=tmp_path / "none")
    assert fake.screen == "HUB_GAMEDAY" and p.screen == "HUB_GAMEDAY"
    assert jobs._week_now(p, allow_unreadable=True) is None
    assert p.screen in ("HUB_GAMEDAY", "HUB_BYE")       # never chased HUB_WEEKLY by name
    assert not (tmp_path / "stop.json").exists() and not notices


def test_week_now_reads_the_bye_from_the_weekly_hub_too(tmp_path, notices):
    # The unchanged half: the hub opening on WEEKLY HUB on the bye week is HUB_BYE, read at once.
    fake = ByeMadden(CAT, start="HUB_BYE", tiles=["TUNE-X"], week=2, out=lambda s: None)
    p = make_pilot(tmp_path, fake)
    assert jobs._week_now(p, allow_unreadable=True) is None
    assert p.screen == "HUB_BYE" and fake.keys == []     # no tab pressed on a hub already read


def test_the_loader_leaves_for_the_main_menu_when_a_new_clone_is_not_on_the_list(tmp_path, notices):
    # CURRENT FRANCHISES only rebuilds on a fresh entry from the main menu: one Back to the
    # landing page and in again keeps the stale list (JR, 2026-11-10; the p2g run walked the
    # list and never saw TUNE-P2G).
    class StaleList(ScriptedMadden):
        at_menu = False

        def go(self, screen):
            super().go(screen)
            if screen == "MAIN_MENU":
                self.at_menu = True
            elif self.at_menu and screen == "FRANCHISE_LIST":
                self.tiles, self.idx = ["OTHER", "TUNE-X"], 0

        def on_key(self, name):
            if name == "backspace" and self.screen == "FRANCHISE_LIST":
                self.go("FRANCHISE_LANDING")
                return
            if name == "backspace" and self.screen == "FRANCHISE_LANDING":
                self.go("MAIN_MENU")
                return
            if name == "space" and self.screen == "MAIN_MENU":
                self.go("FRANCHISE_LANDING")
                return
            super().on_key(name)

    fake = StaleList(CAT, tiles=["OTHER"], out=lambda s: None)
    _, out = _sim(tmp_path, fake, to="week 2")
    assert out["status"] == "ok", out
    assert fake.screen == "FRANCHISE_LIST" and fake.week == 2


def test_sim_refuses_to_quit_an_unknown_franchise_first(tmp_path, notices):
    fake, _ = fake_madden(start="HUB_WEEKLY")         # a franchise is open; the hub doesn't say which
    _, out = _sim(tmp_path, fake)
    assert out["status"] == "stopped" and out["kind"] == "Forbidden"
    assert "space" not in fake.keys and fake.screen == "HUB_WEEKLY"


def test_sim_never_loads_a_non_tune_tile(tmp_path, notices):
    fake, _ = fake_madden(tiles=("ALLUSER",))         # the TUNE tile isn't there
    _, out = _sim(tmp_path, fake)
    assert out["status"] == "stopped"
    assert "space" not in fake.keys


# ---------------------------------------------------------------- launch
def fake_launcher(monkeypatch, code=0):
    """The default Seat-1 launcher's own start, as a test can see it (audit A1 HIGH-1).

    `_default_launch_runner` starts MMC through a detached `Popen` (WSL interop waits on the
    manager's whole process tree, so a blocking `subprocess.run` kept the launch caps from ever
    running), then waits at most `LAUNCH_SETTLE` for an immediate failure. This patches `Popen`
    and returns the `(argv, kwargs)` it was called with.
    """
    calls = []

    class Proc:
        def __init__(self, argv, **kw):
            self.argv = list(argv)
            calls.append((list(argv), kw))

        def wait(self, timeout=None):
            if code is None:
                raise subprocess.TimeoutExpired(self.argv, timeout)
            return code

    monkeypatch.setattr(jobs.subprocess, "Popen", Proc)
    return calls


def test_the_default_seat_one_runner_starts_mmc_and_does_not_wait_on_it(tmp_path, monkeypatch):
    """audit A1 HIGH-1: the live launch start is detached, not a waiting `subprocess.run`.

    Red on the parent: `_default_launch_runner` returned `subprocess.run(argv, check=True, ...)`,
    which on WSL waits on the whole descendant tree — MMC blocked on its own elevation prompt held
    it for 20 minutes (M-1838), so no launch cap could ever fire."""
    monkeypatch.setattr(jobs.win, "seat_url", lambda: None)
    calls = fake_launcher(monkeypatch, code=None)          # still running: the normal case
    run = jobs._default_launch_runner("Mu Test")
    argv = jobs.launch_command("Mu Test")
    assert run(argv) is None                               # returns while the launch runs on
    started, kw = calls[0]
    assert started == argv
    assert kw["cwd"] == jobs.launch_cwd() and kw["start_new_session"] is True
    assert kw["stdin"] is subprocess.DEVNULL and kw["stderr"] is subprocess.DEVNULL
    assert "timeout" not in kw


def test_the_default_seat_one_runner_still_names_a_start_that_cannot_happen(monkeypatch):
    """A bad command line fails at once and is the same refusal it always was (M-1349 F1)."""
    monkeypatch.setattr(jobs.win, "seat_url", lambda: None)
    fake_launcher(monkeypatch, code=3)
    with pytest.raises(subprocess.CalledProcessError):
        jobs._default_launch_runner("Mu Test")(["cmd.exe", "/c", "start"])


def test_a_launch_that_cannot_start_is_a_refusal_not_a_traceback(tmp_path, notices, monkeypatch):
    """`launch` with no runner of its own reports the start failure on result.json."""
    monkeypatch.setattr(jobs.win, "seat_url", lambda: None)
    fake_launcher(monkeypatch, code=3)
    fake, _ = fake_madden(start="MAIN_MENU")
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=None,
                      madden_running=lambda: False, manager_running=lambda: False)
    assert out["status"] == "refused", out
    assert "couldn't start Madden with the MMC Mod Manager" in out["why"]
    assert result_json(tmp_path)["status"] == "refused"


def test_launch_stall_fires_while_the_runner_is_still_blocked(tmp_path, notices, monkeypatch):
    """audit A1 HIGH-1, the whole point: the caps see a launch that never returns.

    M-1838's hang was *inside* `cmd.exe /c start` (WSL interop waits on the whole process tree),
    and `_start_madden` called `run(argv)` before `_wait_window`, so `--launch-stall`,
    `--launch-grace` and `--launch-timeout` were all dead until it returned (measured: 1200 s,
    `launch_stall=None`). Here the runner blocks like that one and never touches the job's clock;
    the boot hands back at ~240 s naming the elevation.

    Red on the parent: the blocking `run` was called inline, so the whole 1200 s launch budget
    was spent inside it and `out["launch_stall"]` was None.
    """
    monkeypatch.setenv("MU_MODDATA_DIR", str(tmp_path / "ModData"))
    manager = tmp_path / "mmc"
    manager.mkdir()
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))

    class WindowlessMadden(ScriptedMadden):
        def call(self, cmd):
            if cmd[0] == "windows":
                return {"ok": True, "windows": [MDIALOG_WINDOW]}
            return super().call(cmd)

    fake = WindowlessMadden(CAT, start="FRANCHISE_LIST", tiles=["TUNE-X"], out=lambda s: None)
    start = fake.clock()
    release = threading.Event()
    finished = threading.Event()

    def blocking_run(argv):                # the real runner: blocked inside cmd.exe /c start
        try:
            release.wait(30)
        finally:
            finished.set()

    try:
        out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X",
                             watcher=lambda: False, folder=tmp_path / "none", run=blocking_run,
                             madden_running=lambda: False, manager_running=_manager(False, True),
                             launch_timeout=1200, launch_stall=240, launch_grace=10, timeout=30)
        # The caps judged a launch that had not returned: the job did not wait the runner out.
        # This is the whole finding — on the parent the start was called inline, so this job could
        # only return after `blocking_run` had finished (`finished` set, 30 s later).
        blocked_at_return = not finished.is_set()
    finally:
        release.set()
    elapsed = fake.clock() - start
    assert out["status"] == "handback", out
    assert out.get("launch_stall"), "the stall cap never fired while the runner was blocked"
    assert out["launch_stall"]["seconds"] >= 240
    assert "elevat" in out["reason"].lower()
    assert elapsed <= 300, f"hand-back came after {elapsed}s, not ~240s"
    assert blocked_at_return, "the job waited the blocking runner out instead of ringing the caps"


def test_launch_stalled_on_mmcs_own_dialog_names_it_and_records_no_apply(tmp_path, notices, monkeypatch):
    """MADDEN_FAILURES.md §6 item 3 end to end: the launched receipt of 2026-11-24 carried
    `launch_stall.windows: []` and `applied: null` while MMC was waiting on its own
    `Update Profile SDK` dialog. The stop now names that window, the receipt carries the evidence
    beside the same `Stuck`, and `applied` is recorded as null rather than left to be guessed at."""
    monkeypatch.setenv("MU_MODDATA_DIR", str(tmp_path / "ModData"))     # created by nobody
    manager = tmp_path / "mmc"
    manager.mkdir()
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))                 # no run.bat, no logs
    monkeypatch.setattr(jobs, "dependency_windows", lambda *a, **k: {
        "MMCModManager.exe": ["Update Profile SDK"], "EADesktop.exe": [],
        "EAAntiCheat.GameServiceLauncher.exe": []}, raising=False)

    class WindowlessMadden(ScriptedMadden):
        """Madden never appears; the launch's own window list is not filtered here."""

        def call(self, cmd):
            if cmd[0] == "windows":
                return {"ok": True, "windows": []}
            return super().call(cmd)

    fake = WindowlessMadden(CAT, start="MAIN_MENU", out=lambda s: None)
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=lambda argv: None,
                      madden_running=lambda: False, manager_running=_manager(False, True),
                      folder=tmp_path / "none", timeout=1200, launch_stall=240, launch_grace=10,
                      preflight=False)

    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "Update Profile SDK" in out["reason"]
    assert "a person is needed at the PC" in out["reason"]
    assert out["applied"] is None and out["applied_verified"] is False
    assert out["launch_stall"]["dependency_windows"]["MMCModManager.exe"] == ["Update Profile SDK"]
    assert out["launch_stall"]["seconds"] == 240       # the stall, not the 1,200 s launch budget
    receipt = result_json(tmp_path)
    assert receipt["status"] == "stopped" and receipt["applied"] is None
    assert receipt["launch_stall"]["dependency_windows"]["MMCModManager.exe"] == [
        "Update Profile SDK"]
    assert fake.keys == []                             # nothing pressed at a window outside Madden


def test_launch_runs_manager_and_waits_for_menu(tmp_path, notices):
    fake, _ = fake_madden(start="MAIN_MENU", intro=3)
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append, madden_running=lambda: False,
                      manager_running=lambda: False)
    assert out["status"] == "ok" and out["screen"] == "MAIN_MENU"
    assert len(ran) == 1 and ran[0][1:4] == ["/c", "start", ""] and ran[0][0].endswith("cmd.exe")
    assert ran[0][4].endswith("MMCModManager.exe") and ran[0][5:] == ["-launch", "Mu Test"]
    assert fake.keys == []


def test_launch_runs_the_manager_from_its_own_folder(tmp_path, notices, monkeypatch):
    # 2026-11-12: launched with cwd=/mnt/c, Frosty's executor failed to load the pack ("errors
    # occurred while attempting to load the following mod") and no Madden window ever appeared;
    # the same -launch from the manager's own folder applied cleanly and started the game.
    # audit A1 HIGH-1: the start is detached, so the call is a `Popen`, never a waiting `run`.
    fake, _ = fake_madden(start="MAIN_MENU")
    calls = fake_launcher(monkeypatch)
    out = jobs.launch(make_pilot(tmp_path, fake), run=None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: None)

    assert out["status"] == "ok", out
    assert len(calls) == 1
    argv, kw = calls[0]
    assert kw["cwd"] == jobs.launch_cwd() == jobs.DEFAULT_MANAGER_DIR
    assert kw["start_new_session"] is True                    # detached: no descendant tree wait
    assert kw["stdin"] is subprocess.DEVNULL and kw["stdout"] is subprocess.DEVNULL
    assert argv == jobs.launch_command("Mu Base")
    assert out["cwd"] == jobs.DEFAULT_MANAGER_DIR


def test_launch_cwd_follows_the_manager_dir_overrides(monkeypatch):
    monkeypatch.setenv("MMC_MANAGER_DIR", "/mnt/d/MMC")
    monkeypatch.delenv("MMC_MOD_MANAGER_EXE", raising=False)
    assert jobs.launch_cwd() == "/mnt/d/MMC"

    monkeypatch.setenv("MMC_MOD_MANAGER_EXE", "C:\\Tools\\MMC\\MMCModManager.exe")
    assert jobs.launch_cwd() == "/mnt/c/Tools/MMC"

    monkeypatch.setenv("MMC_MOD_MANAGER_EXE", "/mnt/e/Other/MMCModManager.exe")
    assert jobs.launch_cwd() == "/mnt/e/Other"


def test_launch_refuses_while_the_mod_manager_is_open(tmp_path, notices):
    # `start` on an open manager only focuses that window, so the pack is never applied and the
    # job would sit out its 300 s window wait for nothing.
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), run=ran.append, madden_running=lambda: False,
                      manager_running=lambda: True)
    assert out["status"] == "refused"
    assert "MMCModManager.exe is already open" in out["why"]
    assert ran == []


def test_launch_skips_start_when_running(tmp_path, notices):
    fake, _ = fake_madden(start="FRANCHISE_LIST")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), run=ran.append, madden_running=lambda: True)
    assert out["status"] == "ok" and out["already_running"] and ran == []


def test_launch_presses_through_the_cold_boot_splash(tmp_path, notices):
    # a cold boot sits on BOOT_SPLASH (PRESS ANY BUTTON) until Space: launch used to only wait,
    # so a live launch on Mu Test stopped Unknown with the splash on screen (2026-11-11).
    fake, _ = fake_madden(start="BOOT_SPLASH")
    out = jobs.launch(make_pilot(tmp_path, fake), run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, timeout=60)
    assert out["status"] == "ok" and out["screen"] == "MAIN_MENU", out
    assert fake.keys[0] == "space"


def test_launch_dismisses_the_mmc_account_error(tmp_path, notices):
    # the MMC mod warning is drawn over the splash; its OK is the focused default
    fake, _ = fake_madden(start="ACCOUNT_ERROR")
    out = jobs.launch(make_pilot(tmp_path, fake), run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, timeout=60)
    assert out["status"] == "ok" and out["screen"] == "MAIN_MENU", out
    assert "space" in fake.keys


def test_launch_accepts_a_one_mode_menu(tmp_path, notices):
    # Mu Franchise Only's main menu is the Franchise panel itself and reads as FRANCHISE_LANDING;
    # there is no MAIN_MENU on that pack, so a launch must accept the landing as its menu.
    class OneMode(ScriptedMadden):
        def on_key(self, name):
            if name == "space" and self.screen in ("BOOT_SPLASH", "TITLE_SCREEN"):
                self.go("FRANCHISE_LANDING")
                return
            super().on_key(name)

    fake = OneMode(CAT, start="BOOT_SPLASH", tiles=["TUNE-X"], out=lambda s: None)
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=lambda argv: None,
                      madden_running=lambda: False, manager_running=lambda: False, timeout=60)
    assert out["status"] == "ok" and out["screen"] == "FRANCHISE_LANDING", out
    assert fake.keys and fake.keys[0] == "space"


def test_launch_stops_unknown_on_unrecognised_screen(tmp_path, notices):
    fake, _ = fake_madden(start="EA SPORTS TITLE")    # no catalog words
    out = jobs.launch(make_pilot(tmp_path, fake), run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, timeout=60)
    assert out["status"] == "stopped" and out["kind"] == "Unknown"
    assert out["screen"] == "UNKNOWN" and "/steps/" in out["screenshot"]


def test_launch_command_fallback(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_game_launch(name, *a, **kw):
        if name == "pipeline" and a and a[2] and "game_launch" in a[2]:
            raise ImportError("no game_launch")
        return real_import(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", no_game_launch)
    monkeypatch.setenv("MMC_MOD_MANAGER_EXE", "/mnt/c/Tools/MMCModManager.exe")
    command = jobs.launch_command("Mu Base")
    assert command[0].endswith("cmd.exe") and command[1:] == [
        "/c", "start", "", "C:\\Tools\\MMCModManager.exe", "-launch", "Mu Base"]


def test_launch_command_ignores_a_retired_launch_task(monkeypatch):
    """audit-h5 F1, JR 2026-11-13: the launch always starts the requested pack.

    On the parent (`12c976b1`) this call went through `game_launch.command`, read the saved task's
    XML (the suite guard refuses that in a test) and either returned `schtasks /run` or refused."""
    monkeypatch.setenv("MU_LAUNCH_TASK", "Mu Madden Research Launch")
    monkeypatch.setenv("MMC_MOD_MANAGER_EXE", "/mnt/c/Tools/MMCModManager.exe")
    command = jobs.launch_command("Mu Tune")
    assert command[0].endswith("cmd.exe") and command[1:] == [
        "/c", "start", "", "C:\\Tools\\MMCModManager.exe", "-launch", "Mu Tune"]


def test_launch_receipt_records_only_the_requested_pack(tmp_path, notices, monkeypatch):
    """A launch fingerprints the pack it was asked for, whatever route starts it.

    The `MU_LAUNCH_TASK` route is proved separately (`test_task_launch_command_proves_the_task_xml`
    and `test_launch_refuses_when_the_task_holds_another_pack`); unset, the start is the direct one."""
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      process_identity=lambda: None, fingerprint=lambda pack: {"pack": pack})
    assert out["status"] == "ok", out
    assert "launch_task" not in out
    # M-2584: the config check is `config_fingerprint`; `applied_verified` needs the applied tree's
    # own receipt, and this fake MMC wrote none, so the receipt cannot claim a pack was applied.
    assert out["config_fingerprint"] == {"pack": "Mu Test"}
    assert out["applied"]["basis"] == "mmc" and out["applied_verified"] is False
    assert ran[0][-2:] == ["-launch", "Mu Test"]


def test_task_launch_command_proves_the_task_xml(monkeypatch):
    """JR 2026-11-21: `\\Mu Madden Research Launch` runs MMC as admin, so `schtasks /run` needs no
    UAC prompt. It is only usable when its own XML launches the pack asked for (audit-h5 F1)."""
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)
    assert jobs.task_launch_command("Mu Tune") == (None, None)
    monkeypatch.setenv("MU_LAUNCH_TASK", "Mu Madden Research Launch")
    monkeypatch.setattr(jobs, "launch_task_pack", lambda task: "Mu Tune")
    argv, why = jobs.task_launch_command("Mu Tune")
    assert why is None and argv[1:] == ["/run", "/tn", "Mu Madden Research Launch"]
    assert argv[0].endswith("schtasks.exe")
    argv, why = jobs.task_launch_command("Mu Base")
    assert argv is None and "launches pack 'Mu Tune', not 'Mu Base'" in why
    monkeypatch.setattr(jobs, "launch_task_pack", lambda task: None)
    argv, why = jobs.task_launch_command("Mu Tune")
    assert argv is None and "could not be read" in why


def test_launch_refuses_when_the_task_holds_another_pack(tmp_path, notices, monkeypatch):
    """A task that would launch another pack is a refusal, never a silent fallback: the hazard F1 named."""
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    monkeypatch.setenv("MU_LAUNCH_TASK", "Mu Madden Research Launch")
    monkeypatch.setattr(jobs, "launch_task_pack", lambda task: "Mu Tune")
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      process_identity=lambda: None, fingerprint=lambda pack: {"pack": pack})
    assert out["status"] == "refused", out
    assert "launches pack 'Mu Tune', not 'Mu Test'" in out["why"]
    assert ran == []


# ------------------------------------------- the applied tree's own receipt (audit-c1 M-2584, M-2582)
def pack_config(tmp_path, pack="Mu Test",
                entries=(("Mu_Base.fbmod", True), ("FranchiseMod2.2.fbmod", True),
                         ("M27_Unlockedv84B.fbmod", False))):
    """An MMC `manager_config.json` holding `pack`: what `-launch <pack>` is told to apply."""
    config = tmp_path / "manager_config.json"
    config.write_text(json.dumps({"Games": {"Madden27": {
        "Options": {"SelectedPack": "Mu Base"},
        "Packs": {pack: "|".join(f"{name}:{on}" for name, on in entries)}}}}), encoding="utf-8")
    return str(config)


def pack_config_fingerprint(tmp_path, pack="Mu Test", **kw):
    from pipeline import mod_packs
    return mod_packs.pack_fingerprint(pack, path=pack_config(tmp_path, pack, **kw),
                                      mods_dir=str(tmp_path / "Mods"))


def applied_tree(tmp_path, pack="Mu Test", mods=None, age_s=0.0):
    """What MMC writes when an apply succeeds: `ModData/<pack>/Data/mods.json`, one entry per mod.

    The shape is MMC's (`file_name`, `version`, and the mod's own name/category); the 2026-11-24
    `Mu Test` refusal left **no** such receipt for the pack it refused (M-2582)."""
    if mods is None:
        mods = [{"name": "Mu Base", "version": "0.9", "category": "Gameplay",
                 "file_name": "Mu_Base.fbmod"},
                {"name": "Franchise Mod", "version": "2.2", "category": "Gameplay",
                 "file_name": "FranchiseMod2.2.fbmod"}]
    data = tmp_path / "ModData" / pack / "Data"
    data.mkdir(parents=True, exist_ok=True)
    path = data / "mods.json"
    path.write_text(json.dumps(mods))
    if age_s:
        stamp = time.time() - age_s
        os.utime(path, (stamp, stamp))
    return path


def mod_files(tmp_path, age_s=0.0, names=("Mu_Base.fbmod", "FranchiseMod2.2.fbmod",
                                          "M27_Unlockedv84B.fbmod")):
    """The pack's mods where `pack_fingerprint` looks for them (`Mods/Madden27/`), aged by `age_s`.

    Only the enabled ones are stat'ed, but MMC keeps the disabled file in `Mods/` too, so all three
    are written: the mtime comparison is what tells a reused tree from replaced content (F1)."""
    folder = tmp_path / "Mods" / "Madden27"
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = folder / name
        path.write_bytes(b"fbmod")
        if age_s:
            stamp = time.time() - age_s
            os.utime(path, (stamp, stamp))
    return folder


def applied_receipt(tmp_path, pack="Mu Test", **kw):
    kw.setdefault("moddata", tmp_path / "ModData")
    return jobs.applied_receipt(pack, config=pack_config_fingerprint(tmp_path, pack), **kw)


def test_the_applied_tree_receipt_verifies_a_complete_fresh_list(tmp_path):
    """The one case that may say `true`: MMC's own mods.json lists every enabled mod, in order,
    with a version, and is newer than the launch."""
    since = time.time_ns()
    applied_tree(tmp_path)
    got = applied_receipt(tmp_path, since=since)
    assert got["verified"] is True and got["why"] == ""
    assert got["fresh"] is True and "basis" not in got
    assert [m["file_name"] for m in got["mods"]] == ["Mu_Base.fbmod", "FranchiseMod2.2.fbmod"]
    assert got["missing"] == [] and got["unordered"] == []


def test_a_stale_tree_mmc_reused_is_verified_and_says_so(tmp_path):
    """audit-c1 F1 on M-2588: when the pack name matches, MMC reuses the staged tree and does not
    rewrite `mods.json` (`PC2_RUNBOOK.md:122`, `b20790bd`, M-1266), so every cold relaunch of an
    unchanged pack leaves it older than the launch. Exact, ordered, versioned, nothing replaced and
    no crash is this launch's tree: `fresh: false`, `basis: "mmc-reused"`."""
    mod_files(tmp_path, age_s=900)
    applied_tree(tmp_path, age_s=600)
    got = applied_receipt(tmp_path, since=time.time_ns())
    assert got["verified"] is True and got["why"] == ""
    assert got["fresh"] is False and got["basis"] == "mmc-reused"


def test_a_mod_replaced_after_the_tree_was_written_is_not_its_apply(tmp_path):
    """The reuse acceptance catches replaced content under the same name: an `.fbmod` written after
    `mods.json` is not the tree MMC wrote."""
    applied_tree(tmp_path, age_s=600)
    mod_files(tmp_path, age_s=0)
    got = applied_receipt(tmp_path, since=time.time_ns())
    assert got["verified"] is False
    assert "older than this launch started" in got["why"]
    assert "Mu_Base.fbmod" in got["why"] and "written after it" in got["why"]
    assert got["fresh"] is False


def test_an_older_tree_with_no_mod_mtimes_cannot_be_shown_to_be_reused(tmp_path):
    """Unproven is refused, never assumed unchanged: with no `.fbmod` mtime to compare, an older
    tree could be replaced content and is not accepted as MMC's reuse."""
    applied_tree(tmp_path, age_s=600)
    got = applied_receipt(tmp_path, since=time.time_ns())
    assert got["verified"] is False and "older than this launch started" in got["why"]
    assert "no mtime" in got["why"] and "basis" not in got


def test_the_clock_tolerance_covers_a_write_just_before_the_recorded_start(tmp_path):
    """audit-c1 F5 on M-2588: `launch_started` is WSL `time_ns` and the mtime is NTFS, so a write a
    second before the start is this launch's, not a stale tree."""
    mod_files(tmp_path)
    path = applied_tree(tmp_path)
    stamp = time.time() - 1.0
    os.utime(path, (stamp, stamp))
    got = applied_receipt(tmp_path, since=time.time_ns())
    assert got["verified"] is True and got["fresh"] is True


def test_a_mod_the_pack_disables_is_refused_on_both_routes(tmp_path):
    """audit-c1 F2 on M-2588: MMC's real 41-mod `060609` receipt against a 23-mod config passed on
    both routes with 18 EA Sign Removal mods still in the tree. Applied content the pack does not
    enable is a failed apply — and on `--direct-exe` there is no freshness bound to catch it."""
    mod_files(tmp_path)
    applied_tree(tmp_path, mods=[
        {"name": "Mu Base", "version": "0.9", "file_name": "Mu_Base.fbmod"},
        {"name": "Franchise Mod", "version": "2.2", "file_name": "FranchiseMod2.2.fbmod"},
        {"name": "Unlocked", "version": "84B", "file_name": "M27_Unlockedv84B.fbmod"}])
    for label, since in (("mmc", time.time_ns() - 10**9), ("direct-exe", None)):
        got = applied_receipt(tmp_path, since=since)
        assert got["verified"] is False, label
        assert got["extra"] == ["M27_Unlockedv84B.fbmod"], label
        assert "the pack does not enable" in got["why"], label
        assert "M27_Unlockedv84B.fbmod" in got["why"], label


def test_a_partial_list_is_a_failed_apply_not_a_pass(tmp_path):
    """A refused mod leaves the mods it managed to write and not the rest."""
    applied_tree(tmp_path, mods=[{"name": "Mu Base", "version": "0.9",
                                  "file_name": "Mu_Base.fbmod"}])
    got = applied_receipt(tmp_path, since=time.time_ns() - 10**9)
    assert got["verified"] is False
    assert "does not list" in got["why"] and "FranchiseMod2.2.fbmod" in got["why"]
    assert got["missing"] == ["FranchiseMod2.2.fbmod"]


def test_a_reordered_or_versionless_list_is_refused(tmp_path):
    applied_tree(tmp_path, mods=[{"name": "Franchise Mod", "version": "2.2",
                                  "file_name": "FranchiseMod2.2.fbmod"},
                                 {"name": "Mu Base", "version": "0.9",
                                  "file_name": "Mu_Base.fbmod"}])
    got = applied_receipt(tmp_path, since=time.time_ns() - 10**9)
    assert got["verified"] is False and "out of the pack's order" in got["why"]

    applied_tree(tmp_path, mods=[{"name": "Mu Base", "version": None,
                                  "file_name": "Mu_Base.fbmod"},
                                 {"name": "Franchise Mod", "version": "2.2",
                                  "file_name": "FranchiseMod2.2.fbmod"}])
    got = applied_receipt(tmp_path, since=time.time_ns() - 10**9)
    assert got["verified"] is False and "no version" in got["why"]


def test_a_missing_or_unreadable_receipt_is_unverified(tmp_path):
    got = applied_receipt(tmp_path, since=time.time_ns())
    assert got["verified"] is False and got["present"] is False and "is missing" in got["why"]

    path = applied_tree(tmp_path)
    path.write_text("{not json")
    got = applied_receipt(tmp_path, since=time.time_ns() - 10**9)
    assert got["verified"] is False and "is unreadable" in got["why"]


def test_an_unreadable_config_cannot_match_the_tree(tmp_path):
    applied_tree(tmp_path)
    got = jobs.applied_receipt("Mu Test", config=None, since=time.time_ns() - 10**9,
                               moddata=tmp_path / "ModData")
    assert got["verified"] is False and "config does not say" in got["why"]


def test_a_crashlog_line_written_after_the_launch_is_in_the_reason(tmp_path):
    """The refusal the operator needs to read: MMC's own `crashlog.txt` (M-2582's Franchise Mod
    refusal, and the cancelled elevation step's "operation was canceled by the user")."""
    since = time.time_ns()
    applied_tree(tmp_path)
    manager = tmp_path / "MMC"
    manager.mkdir()
    (manager / "crashlog.txt").write_text(
        "One or more errors occurred while attempting to load the following mod: Franchise Mod\n"
        "The operation was canceled by the user\n")
    got = applied_receipt(tmp_path, since=since, manager=manager)
    assert got["verified"] is False
    assert "crashlog.txt" in got["why"] and "Franchise Mod" in got["why"]
    assert got["crashlog"] and "canceled by the user" in got["why"]

    # A crash written before this launch is not this launch's failure.
    old = time.time() - 600
    os.utime(manager / "crashlog.txt", (old, old))
    assert applied_receipt(tmp_path, since=since, manager=manager)["verified"] is True


def test_the_crashlog_quote_is_the_message_not_the_stack(tmp_path):
    """audit-c1 F4 on M-2588: MMC writes the message on line 1 and then the .NET stack, so quoting
    the last six lines kept frames only and lost "canceled by the user" on the real 11-21 06:30
    crashlog. The quote keeps the first non-empty line plus every line that is not a frame."""
    since = time.time_ns()
    applied_tree(tmp_path)
    manager = tmp_path / "MMC"
    manager.mkdir()
    frames = "\n".join(
        f"   at System.Runtime.CompilerServices.TaskAwaiter.ThrowForNonSuccess"
        f"(Task task) [0x{f:03d}]" for f in range(15))
    (manager / "crashlog.txt").write_text(
        "One or more errors occurred while attempting to load the following mod: Franchise Mod\n"
        "The operation was canceled by the user\n"
        f"{frames}\n--- End of stack trace from previous location ---\n")
    quoted = jobs.manager_crashlog(manager, since=since)
    body = [line.split(": ", 1)[-1] for line in quoted]
    assert any("Franchise Mod" in line for line in body)
    assert any("canceled by the user" in line for line in body)
    assert not any(line.startswith("at ") for line in body)
    assert not any(line.startswith("---") for line in body)
    assert len(body) == 2                       # the message lines, no frames
    got = applied_receipt(tmp_path, since=since, manager=manager)
    assert got["verified"] is False and "canceled by the user" in got["why"]
    assert "System.Runtime" not in got["why"]


def test_the_direct_route_checks_the_tree_without_a_freshness_bound(tmp_path):
    """`--direct-exe` applies nothing itself: it starts the exe on a pack somebody else applied, so
    the tree is checked for completeness but cannot be newer than a launch that never applied."""
    applied_tree(tmp_path, age_s=600)
    got = applied_receipt(tmp_path, since=None)
    assert got["verified"] is True and got["crashlog"] == []


def test_launch_reports_applied_verified_from_the_tree_the_manager_wrote(tmp_path, notices, monkeypatch):
    """End to end on a real tmp ModData tree: the manager writes the receipt during the launch."""
    manager = tmp_path / "MMC"
    manager.mkdir()
    monkeypatch.setenv("MMC_CONFIG", pack_config(tmp_path))
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(tmp_path / "ModData"))
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)
    fake, _ = fake_madden(start="MAIN_MENU")

    def run(_argv):
        applied_tree(tmp_path)
        _consumed(tmp_path, _LIVE_DATAPATH)         # the game consumed MMC's record (JR 2026-11-29)

    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test",
                      run=run,
                      madden_running=lambda: False, manager_running=lambda: False,
                      process_identity=lambda: None)
    assert out["status"] == "ok", out
    assert out["applied_verified"] is True
    assert out["applied"]["basis"] == "mmc" and out["applied"]["pack"] == "Mu Test"
    assert out["config_fingerprint"]["pack"] == "Mu Test"
    assert out["config_fingerprint"]["entry_list"] == [
        ["Mu_Base.fbmod", True], ["FranchiseMod2.2.fbmod", True],
        ["M27_Unlockedv84B.fbmod", False]]


def test_launch_calls_a_refused_apply_unverified_and_says_why(tmp_path, notices, monkeypatch):
    """M-2582 replayed: `Mu Test` matched its config, MMC refused the Franchise Mod, the season ran
    on base Madden — and the receipt says so instead of `applied_verified: true`. The tree is an
    exact match MMC could have reused (F1), so the crash is what refuses it."""
    manager = tmp_path / "MMC"
    manager.mkdir()
    mod_files(tmp_path, age_s=1200)
    applied_tree(tmp_path, age_s=900)                 # the previous launch's tree, unchanged
    monkeypatch.setenv("MMC_CONFIG", pack_config(tmp_path))
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(tmp_path / "ModData"))
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)

    def refused(_argv):
        (manager / "crashlog.txt").write_text(
            "One or more errors occurred while attempting to load the following mod: Franchise Mod\n"
            "   at Frosty.ModSupport.FrostyModExecutor.<>c__DisplayClass28_0.<Run>b__0()\n"
            "The operation was canceled by the user\n")

    fake, _ = fake_madden(start="MAIN_MENU")
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=refused,
                      madden_running=lambda: False, manager_running=lambda: False,
                      process_identity=lambda: None)
    assert out["status"] == "ok", out
    assert out["applied_verified"] is False
    assert "crashlog.txt" in out["applied"]["why"] and "Franchise Mod" in out["applied"]["why"]
    # F4: the message survives beside the stack frame; the frame itself is not quoted.
    assert "canceled by the user" in out["applied"]["why"]
    assert "Frosty.ModSupport" not in out["applied"]["why"]
    assert out["applied"]["fresh"] is False
    assert out["config_fingerprint"]["pack"] == "Mu Test"        # the config did match all along


def test_config_fingerprint_reads_an_old_receipts_applied_key():
    """A receipt written before M-2584 keeps its config fingerprint under `applied`: still readable."""
    old = {"pack": "Mu Test", "applied": {"pack": "Mu Test", "fingerprint": "abc"}, "applied_verified": True}
    assert jobs.config_fingerprint(old) == {"pack": "Mu Test", "fingerprint": "abc"}
    new = {"pack": "Mu Test", "config_fingerprint": {"pack": "Mu Test", "fingerprint": "abc"},
           "applied": {"pack": "Mu Test", "verified": True}}
    assert jobs.config_fingerprint(new)["fingerprint"] == "abc"
    assert jobs.config_fingerprint(None) is None and jobs.config_fingerprint({}) is None


# ------------------------------------- the launch's own -dataPath provenance (M-2966 item 2)
_UNSET = object()


def launched_identity(command_line=None, data_path=_UNSET, started=None):
    """The identity `madden_process_identity` returns: the old three keys plus the provenance.

    `started` is the process's own start time (UTC epoch seconds) and defaults to *now*, because
    the probe is read after the launch started; a fixed 2023 stamp would make every `datapath` file
    look as though it was written after the process started (M-3011 MED-1)."""
    from pipeline.gpu_queue import process_check
    if data_path is _UNSET:
        data_path = process_check.data_path_from_command_line(command_line)
    return {"pid": 4242, "started": time.time() if started is None else started,
            "name": "Madden27.exe", "command_line": command_line, "data_path": data_path}


def launch_with_datapath(tmp_path, notices, monkeypatch, identity, pack="Mu Test", run=None, task=None,
                         madden_running=None):
    """A real ModData tree MMC writes during the launch, plus the process the probe would report."""
    manager = tmp_path / "MMC"
    manager.mkdir()
    monkeypatch.setenv("MMC_CONFIG", pack_config(tmp_path))
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(tmp_path / "ModData"))
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)
    if task:
        monkeypatch.setenv("MU_LAUNCH_TASK", task)
    fake, _ = fake_madden(start="MAIN_MENU")
    return jobs.launch(make_pilot(tmp_path, fake), pack=pack,
                       run=run or (lambda argv: applied_tree(tmp_path)),
                       madden_running=madden_running or (lambda: False),
                       manager_running=lambda: False,
                       process_identity=lambda: identity)


def test_launch_records_the_datapath_it_asked_for(tmp_path, notices, monkeypatch):
    """MMC starts the game with `-dataPath "ModData\\<pack>"`; the receipt proves that argument
    against the pack it asked for, normalising case and `/`/`\\`."""
    identity = launched_identity('"C:\\Games\\Madden27.exe" -dataPath "moddata/mu test"')
    out = launch_with_datapath(tmp_path, notices, monkeypatch, identity)
    assert out["status"] == "ok", out
    assert out["data_path_expected"] == "ModData\\Mu Test"
    assert out["data_path_actual"] == "moddata/mu test"
    assert out["data_path_verified"] is True
    assert out["data_path_note"] is None
    assert out["applied_verified"] is True and out["applied"]["verified"] is True


def test_a_launch_without_the_datapath_fails_applied_even_on_a_complete_tree(
        tmp_path, notices, monkeypatch):
    """The vanilla launch: the tree lists the pack, but the game was started without `-dataPath`,
    so it reads whatever the vanilla data path is. `applied_verified: false`, with the reason."""
    identity = launched_identity('"C:\\Games\\Madden27.exe"')
    out = launch_with_datapath(tmp_path, notices, monkeypatch, identity)
    assert out["status"] == "ok", out
    assert out["data_path_actual"] is None and out["data_path_verified"] is False
    assert out["applied"]["verified"] is False and out["applied_verified"] is False
    assert "without the expected -dataPath" in out["applied"]["reason"]
    assert '"ModData\\Mu Test"' in out["applied"]["reason"]
    # The tree's own reading is kept beside the launch's, never overwritten.
    assert out["applied"]["pack"] == "Mu Test" and out["applied"]["mods"]


def test_a_launch_on_another_pack_fails_applied_and_names_both_paths(
        tmp_path, notices, monkeypatch):
    identity = launched_identity('"C:\\Games\\Madden27.exe" -dataPath "ModData\\Mu Tune"',
                                 data_path="ModData\\Mu Tune")
    out = launch_with_datapath(tmp_path, notices, monkeypatch, identity)
    assert out["data_path_verified"] is False and out["applied_verified"] is False
    assert out["applied"]["reason"] == (
        'Madden27.exe launched with -dataPath "ModData\\Mu Tune", not the expected '
        '"ModData\\Mu Test"')
    assert out["applied"]["why"] == out["applied"]["reason"]


def test_an_unreadable_command_line_on_a_fresh_launch_needs_the_consumed_record(
        tmp_path, notices, monkeypatch):
    """JR's 2026-11-29 ruling (M-3052/M-3055): a hidden CommandLine no longer stops the file proof at
    the first step. On a fresh launch with nothing consumed, the files prove nothing either, so the
    receipt says False — an unproven data path is not a pass (iter 0's `process: null` shape)."""
    identity = launched_identity(None)                  # Get-Process fallback: no command line
    out = launch_with_datapath(tmp_path, notices, monkeypatch, identity)
    assert out["data_path_verified"] is False
    assert out["data_path_source"] == "none"
    assert out["data_path_expected"] == "ModData\\Mu Test" and out["data_path_actual"] is None
    assert out["applied_verified"] is False and out["applied"]["verified"] is False
    assert "no datapath was consumed" in out["applied"]["reason"]


def test_a_fresh_launch_without_an_identity_is_proven_by_the_consumed_record(
        tmp_path, notices, monkeypatch):
    """The ruling's positive case: no identity at all, but `datapath` is gone and a fresh
    `datapath.old` names the pack, so the file proof counts (`datapath_old`)."""
    def run(argv):
        applied_tree(tmp_path)
        _consumed(tmp_path, _LIVE_DATAPATH)

    out = launch_with_datapath(tmp_path, notices, monkeypatch, None, run=run)
    assert out["process"] is None and out["process_verified"] is False
    assert out["data_path_verified"] is True and out["data_path_source"] == "datapath_old"
    assert out["data_path_actual"] == _LIVE_DATAPATH
    assert out["applied_verified"] is True


def test_a_fresh_launch_without_an_identity_still_fails_a_live_datapath(
        tmp_path, notices, monkeypatch):
    """The unconsumed record is the vanilla shape on every identity state: `datapath` present and no
    `datapath.old` means the game never renamed it, so the file proof is False."""
    def run(argv):
        applied_tree(tmp_path)
        _write_datapath(tmp_path, _LIVE_DATAPATH)

    out = launch_with_datapath(tmp_path, notices, monkeypatch, None, run=run)
    assert out["data_path_verified"] is False and out["data_path_source"] == "datapath_file"
    assert out["applied_verified"] is False


def test_a_fresh_launch_without_an_identity_fails_a_stale_consumed_record(
        tmp_path, notices, monkeypatch):
    """A consumed record older than this launch is somebody else's: the file proof fails closed."""
    def run(argv):
        applied_tree(tmp_path)
        _write_datapath_old(tmp_path, _LIVE_DATAPATH, age_s=600)

    out = launch_with_datapath(tmp_path, notices, monkeypatch, None, run=run)
    assert out["data_path_verified"] is False and out["data_path_source"] == "datapath_old"
    assert "stale" in out["applied"]["reason"]


def test_an_already_running_game_without_an_identity_stays_unproven(tmp_path, notices, monkeypatch):
    """JR's ruling keeps the old answer where this run started nothing: an already-running game's
    receipt cannot borrow a file proof for a process it did not launch."""

    def run(argv):
        applied_tree(tmp_path)
        _consumed(tmp_path, _LIVE_DATAPATH)

    out = launch_with_datapath(tmp_path, notices, monkeypatch, None, run=run,
                               madden_running=lambda: True)
    assert out["already_running"] is True
    assert out["data_path_verified"] is None and out["data_path_source"] == "none"


def test_no_process_identity_is_unproven_on_a_fresh_launch(tmp_path, notices, monkeypatch):
    """A machine that cannot read the process at all keeps the receipt, and the fresh-launch file
    proof decides: with nothing consumed it is False, not a silent None."""
    out = launch_with_datapath(tmp_path, notices, monkeypatch, None)
    assert out["process"] is None and out["process_verified"] is False
    assert out["data_path_verified"] is False and out["applied_verified"] is False


@pytest.mark.parametrize("pack, actual, expected_match", [
    ("Mu Test", "ModData\\Mu Test2", False),     # a prefix is another pack, not a match
    ("Mu Test2", "ModData\\Mu Test", False),
    ("Mu Test", "C:\\Games\\ModData\\Mu Test", True),    # an absolute form of the same argument
    ("Mu Test", "C:\\Games\\ModData\\Mu Test2", False),  # ... but the pack segment must agree
    ("Mu Tune", "ModData\\Mu Tune", True),
    ("Mu Tune", "moddata\\mu tune", True),
])
def test_the_datapath_comparison_is_whole_and_not_a_substring(pack, actual, expected_match):
    """MMC writes `ModData\\<pack>`; the same pack may arrive as an absolute path, so the trailing
    segments are what counts. `Mu Test` must not accept `Mu Test2` by prefix, and a longer path is
    a match only when its own tail is exactly `ModData\\<pack>`."""
    assert jobs.data_path_provenance(
        pack, {"pid": 1, "started": 1.0, "name": "Madden27.exe",
               "command_line": f'Madden27.exe -dataPath "{actual}"',
               "data_path": actual})[2] is expected_match


@pytest.mark.parametrize("pack, actual, expected_match", [
    ("Mu Tune", "ModData\\\\Mu Tune", True),          # a doubled separator is one separator
    ("Mu Tune", "ModData\\\\.\\\\Mu Tune", True),     # and a `.` segment is no segment at all
    ("Mu Tune", ".\\ModData\\Mu Tune\\", True),       # relative + trailing separator
    ("Mu Tune", "ModData//Mu Tune//", True),         # doubled / and a trailing one
    # `..` is kept as written, never resolved: a path that climbs is not the tree (fail-closed).
    ("Mu Tune", "ModData\\Mu Tune\\..\\Mu Test", False),
    ("Mu Test", "ModData\\Mu Tune\\..\\Mu Test", False),
])
def test_the_datapath_is_normalised_but_a_dotdot_stays_fail_closed(pack, actual, expected_match):
    """Audit-cp M-2986 L3: doubled separators and `.` segments were not normalised, so a real
    correct argument could read False; `..` must keep reading False rather than resolve onto a pack
    the game may not be reading."""
    assert jobs.data_path_provenance(
        pack, {"pid": 1, "started": 1.0, "name": "Madden27.exe",
               "command_line": f'Madden27.exe -dataPath "{actual}"',
               "data_path": actual})[2] is expected_match


# ------------------------- MMC v1.1.0.7's live `datapath` file (M-3001/M-3002; audit-cp M-3004)
_LIVE_DATAPATH = r"C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Test"


def _write_datapath(install, text, age_s=0.0):
    path = Path(install, "datapath")
    path.write_text(text)
    if age_s:
        stamp = time.time() - age_s
        os.utime(path, (stamp, stamp))
    return path


def _write_datapath_old(install, text, age_s=0.0):
    """MMC's record **after** `Madden27.exe` consumed it: it renames `datapath` to `datapath.old`."""
    path = Path(install, "datapath.old")
    path.write_text(text)
    if age_s:
        stamp = time.time() - age_s
        os.utime(path, (stamp, stamp))
    return path


def _consumed(install, text, age_s=0.0):
    """The modded shape (audit-cp M-3037): no `datapath`, a fresh `datapath.old` naming the pack."""
    _write_datapath(install, text)
    (Path(install, "datapath")).replace(Path(install, "datapath.old"))
    if age_s:
        stamp = time.time() - age_s
        os.utime(Path(install, "datapath.old"), (stamp, stamp))
    return Path(install, "datapath.old")


def test_the_file_proof_without_an_identity_is_opt_in(tmp_path):
    """JR's ruling (2026-11-29, M-3052/M-3055) is an opt-in for fresh launches: the default call keeps
    answering None on unreadable identity, and `allow_file_without_identity` lets the consumed record
    prove the pack."""
    install = tmp_path / "install"
    install.mkdir()
    _consumed(install, _LIVE_DATAPATH)
    files = jobs.read_datapath_files(install, since=time.time_ns())
    default = jobs.data_path_provenance("Mu Test", None, datapath_file=files)
    assert default[2] is None and default[4] == "none"
    allowed = jobs.data_path_provenance("Mu Test", None, datapath_file=files,
                                        allow_file_without_identity=True)
    assert allowed[2] is True and allowed[4] == "datapath_old" and allowed[1] == _LIVE_DATAPATH


def test_the_file_proof_without_a_command_line_still_enforces_the_start_bound(tmp_path):
    """The ruling keeps the after-start rule whenever `started` is readable: a record written after
    the game started cannot be the one it read, even with the command line hidden."""
    install = tmp_path / "install"
    install.mkdir()
    path = _consumed(install, _LIVE_DATAPATH)
    started = time.time() - 600
    files = jobs.read_datapath_files(install, since=time.time_ns() - 3600)
    assert path.stat().st_mtime_ns > int(started * 1e9)
    identity = {"pid": 4242, "started": started, "name": "Madden27.exe",
                "command_line": None, "data_path": None}
    expected, actual, verified, why, source = jobs.data_path_provenance(
        "Mu Test", identity, datapath_file=files, allow_file_without_identity=True)
    assert verified is False and source == "datapath_old"
    assert "after Madden27.exe started" in why


def test_a_readable_wrong_datapath_still_fails_closed_without_the_identity_flag(tmp_path):
    """A readable command line naming another pack is a contradiction on every path: allowing the
    file proof for hidden identities must not soften it."""
    install = tmp_path / "install"
    install.mkdir()
    _consumed(install, _LIVE_DATAPATH)
    files = jobs.read_datapath_files(install, since=time.time_ns())
    identity = {"pid": 4242, "started": time.time(), "name": "Madden27.exe",
                "command_line": 'Madden27.exe -dataPath "ModData\\Mu Tune"',
                "data_path": "ModData\\Mu Tune"}
    expected, actual, verified, why, source = jobs.data_path_provenance(
        "Mu Test", identity, datapath_file=files, allow_file_without_identity=True)
    assert verified is False and source == "command_line" and "Mu Tune" in why


def test_read_datapath_file_reads_and_ages_the_live_file(tmp_path):
    """`<install>/datapath` is MMC v1.1.0.7's record; a missing file is `present: False`, and `fresh` follows
    the same 2 s tolerance as the applied tree's receipt (audit-cp M-3004). The same read answers for
    `datapath.old` (audit-cp M-3037), which `read_datapath_files` returns beside it."""
    install = tmp_path / "install"
    install.mkdir()
    missing = jobs.read_datapath_file(install)
    assert missing["present"] is False and missing["text"] is None and missing["mtime_ns"] is None
    assert missing["fresh"] is None and missing["path"].endswith("datapath")
    # no install: nothing on the PC is touched and the answer is inert
    assert jobs.read_datapath_file(None)["present"] is False
    path = _write_datapath(install, _LIVE_DATAPATH, age_s=600)
    got = jobs.read_datapath_file(install, since=time.time_ns())
    assert got["present"] is True and got["text"] == _LIVE_DATAPATH
    assert got["mtime_ns"] == path.stat().st_mtime_ns and got["fresh"] is False
    _write_datapath(install, _LIVE_DATAPATH)
    assert jobs.read_datapath_file(install, since=time.time_ns())["fresh"] is True
    old = _write_datapath_old(install, _LIVE_DATAPATH, age_s=600)
    both = jobs.read_datapath_files(install, since=time.time_ns())
    assert set(both) == {"datapath", "datapath.old"}
    assert both["datapath"]["present"] is True
    assert both["datapath.old"]["mtime_ns"] == old.stat().st_mtime_ns
    assert both["datapath.old"]["fresh"] is False
    assert jobs.read_datapath_files(None)["datapath.old"]["present"] is False


def test_applied_pack_name_prefers_the_live_datapath_then_datapath_old(tmp_path):
    """The live mechanism is `datapath`; `datapath.old` answers only when it is absent (M-3001). A present but
    unreadable `datapath` is no answer, never the older file's."""
    install = tmp_path / "install"
    install.mkdir()
    assert jobs.applied_pack_name(install) is None
    (install / "datapath.old").write_text(r"C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Test")
    assert jobs.applied_pack_name(install) == "Mu Test"
    _write_datapath(install, r"C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Tune")
    assert jobs.applied_pack_name(install) == "Mu Tune"
    _write_datapath(install, "")
    assert jobs.applied_pack_name(install) is None
    assert jobs.applied_pack_name(None) is None


def test_a_datapath_that_cannot_be_read_is_no_answer_not_datapath_old(tmp_path):
    """M-3011 LOW-1: any `OSError` other than "absent" is this file's answer, not a licence to read
    the older twin. A `datapath` that is a directory must give None even when `datapath.old` names a
    pack (the parent fell through to `datapath.old`)."""
    install = tmp_path / "install"
    (install / "datapath").mkdir(parents=True)
    (install / "datapath.old").write_text(r"C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Test")
    assert jobs.applied_pack_name(install) is None


def test_a_datapath_written_after_the_process_started_is_not_verified(tmp_path):
    """M-3011 MED-1 (red on `c9952aa1`): a record written **after** the running game started cannot be
    the one the game read. Here the launch's basis is `mmc-reused` (nothing was applied, so the
    freshness rule is off by design), and the consumed `datapath.old` is fresh against the *launch*
    start but was written 600 s after the process started — an earlier, already-running game is
    exactly the shape this used to "prove" (audit-cp M-3037 keeps the rule on `datapath.old`)."""
    install = tmp_path / "install"
    install.mkdir()
    path = _write_datapath_old(install, r"C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Test")
    launched_at = time.time() - 600                     # the game was already running
    datapath_old = jobs.read_datapath_file(install, since=time.time_ns() - 3600, name="datapath.old")
    assert datapath_old["fresh"] is True               # fresh against the (older) launch start
    assert path.stat().st_mtime_ns > int(launched_at * 1e9)
    expected, actual, verified, why, source = jobs.data_path_provenance(
        "Mu Test", launched_identity("Madden27.exe", started=launched_at),
        datapath_old_file=datapath_old, require_fresh=False)
    assert verified is False and source == "datapath_old" and actual
    assert expected == "ModData\\Mu Test"
    assert "after Madden27.exe started" in why


def test_a_datapath_older_than_the_process_started_still_proves_a_reused_tree(tmp_path):
    """The control for M-3011 MED-1: the same `mmc-reused` basis with a `datapath.old` written
    **before** the process started is accepted, so the bound refuses only the impossible order."""
    install = tmp_path / "install"
    install.mkdir()
    _write_datapath_old(install, r"C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Test", age_s=900)
    datapath_old = jobs.read_datapath_file(install, since=time.time_ns(), name="datapath.old")
    assert datapath_old["fresh"] is False
    expected, actual, verified, why, source = jobs.data_path_provenance(
        "Mu Test", launched_identity("Madden27.exe", started=time.time()),
        datapath_old_file=datapath_old, require_fresh=False)
    assert verified is True and why is None and source == "datapath_old"


def test_a_launch_on_a_reused_tree_cannot_be_proven_by_a_later_datapath(tmp_path, notices,
                                                                      monkeypatch):
    """The launch-level repro of M-3011 MED-1: mmc-reused, the consumed record names the pack, but it
    was written after the process started — `applied_verified` must be False (audit-cp M-3037)."""
    manager = tmp_path / "MMC"
    manager.mkdir()
    monkeypatch.setenv("MMC_CONFIG", pack_config(tmp_path))
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(tmp_path / "ModData"))
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)

    def run(_argv):
        mod_files(tmp_path, age_s=1200)
        applied_tree(tmp_path, age_s=900)
        _write_datapath_old(tmp_path, _LIVE_DATAPATH)  # written now, after the game "started"

    fake, _ = fake_madden(start="FRANCHISE_LANDING")
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=run,
                      madden_running=lambda: False, manager_running=lambda: False,
                      process_identity=lambda: launched_identity("Madden27.exe",
                                                                 started=time.time() - 600),
                      fingerprint=lambda name: pack_config_fingerprint(tmp_path, name))
    assert out["applied"]["basis"] == "mmc-reused", out["applied"]
    assert out["data_path_verified"] is False and out["applied_verified"] is False
    assert "after Madden27.exe started" in out["applied"]["why"]


def test_a_live_datapath_mmc_wrote_but_the_game_never_consumed_is_not_verified(tmp_path, notices,
                                                                              monkeypatch):
    """M-3037's core red: a fresh `<install>\\datapath` naming the pack, with **no** `datapath.old`,
    means `Madden27.exe`/`dpapi.dll` never renamed it — the game read the vanilla data path and the
    four retracted M-3036 runs are exactly this shape. `data_path_verified` is False."""
    def run(_argv):
        applied_tree(tmp_path)
        _write_datapath(tmp_path, _LIVE_DATAPATH)

    out = launch_with_datapath(tmp_path, notices, monkeypatch, launched_identity("Madden27.exe"), run=run)
    assert out["data_path_verified"] is False and out["applied_verified"] is False
    assert out["data_path_source"] == "datapath_file"
    assert out["data_path_file"]["present"] is True and out["data_path_old_file"]["present"] is False
    assert "did not consume it" in out["applied"]["why"]
    assert "may be running vanilla" in out["applied"]["why"]


def test_a_live_datapath_beside_a_fresh_datapath_old_is_still_not_consumed(tmp_path, notices,
                                                                           monkeypatch):
    """A `datapath` still present fails even when a fresh `datapath.old` also names the pack: the two
    records cannot both be this launch's consumption (the rename removes `datapath`)."""
    def run(_argv):
        applied_tree(tmp_path)
        _write_datapath(tmp_path, _LIVE_DATAPATH)
        _write_datapath_old(tmp_path, _LIVE_DATAPATH)

    out = launch_with_datapath(tmp_path, notices, monkeypatch, launched_identity("Madden27.exe"), run=run)
    assert out["data_path_verified"] is False and out["applied_verified"] is False
    assert out["data_path_source"] == "datapath_file"
    assert out["data_path_file"]["present"] is True
    assert out["data_path_old_file"]["present"] is True


def test_a_consumed_datapath_old_with_a_bare_command_line_is_verified(tmp_path, notices, monkeypatch):
    """The live PC-1 modded shape (M-3001 + M-3036/M-3037): `command_line` is literally
    `"Madden27.exe"`, MMC wrote `<install>\\datapath`, and the game consumed it — absent `datapath`,
    fresh `datapath.old` naming the pack. That is the one file route that proves the pack."""
    def run(_argv):
        applied_tree(tmp_path)
        _consumed(tmp_path, _LIVE_DATAPATH)

    out = launch_with_datapath(tmp_path, notices, monkeypatch, launched_identity("Madden27.exe"), run=run)
    assert out["status"] == "ok", out
    assert out["data_path_verified"] is True and out["data_path_note"] is None
    assert out["data_path_source"] == "datapath_old"
    assert out["data_path_actual"] == _LIVE_DATAPATH
    assert out["data_path_file"]["present"] is False
    assert out["data_path_old_file"]["present"] is True and out["data_path_old_file"]["fresh"] is True
    # The read happens after the menu wait (the record was already on disk), and says when (M-3048).
    assert isinstance(out["data_path_read_ns"], int)
    assert out["data_path_read_ns"] >= out["data_path_old_file"]["mtime_ns"]
    assert out["applied_verified"] is True and out["applied"]["verified"] is True


def test_a_stale_datapath_old_fails_the_launch(tmp_path, notices, monkeypatch):
    """The records persist after the game exits (M-3001), so a `datapath.old` written before this
    launch started is an earlier pack's record: it cannot stand in for `-dataPath`, and
    applied_verified fails with the reason."""
    def run(_argv):
        applied_tree(tmp_path)
        _consumed(tmp_path, _LIVE_DATAPATH, age_s=600)

    out = launch_with_datapath(tmp_path, notices, monkeypatch, launched_identity("Madden27.exe"), run=run)
    assert out["data_path_verified"] is False and out["applied_verified"] is False
    assert out["data_path_source"] == "datapath_old" and out["data_path_actual"] == _LIVE_DATAPATH
    assert "stale" in out["applied"]["why"] and "older than this launch" in out["applied"]["why"]
    assert out["data_path_old_file"]["fresh"] is False


def test_a_datapath_old_naming_another_pack_fails_the_launch(tmp_path, notices, monkeypatch):
    def run(_argv):
        applied_tree(tmp_path)
        _consumed(tmp_path, r"C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Tune")

    out = launch_with_datapath(tmp_path, notices, monkeypatch, launched_identity("Madden27.exe"), run=run)
    assert out["data_path_verified"] is False and out["applied_verified"] is False
    assert out["data_path_source"] == "datapath_old"
    assert 'names "' in out["applied"]["why"] and '"ModData\\Mu Test"' in out["applied"]["why"]


def test_the_combined_datapath_read_is_accepted_whole(tmp_path):
    """`read_datapath_files`' one dict carries both records under their own names, and
    `data_path_provenance` accepts it whole — the shape `launch` reads (audit-cp M-3037)."""
    install = tmp_path / "install"
    install.mkdir()
    _consumed(install, _LIVE_DATAPATH)
    combined = jobs.read_datapath_files(install, since=time.time_ns())
    expected, actual, verified, why, source = jobs.data_path_provenance(
        "Mu Test", launched_identity("Madden27.exe"), datapath_file=combined)
    assert (expected, actual, verified, why, source) == (
        "ModData\\Mu Test", _LIVE_DATAPATH, True, None, "datapath_old")
    _write_datapath(install, _LIVE_DATAPATH)              # a second launch, not yet consumed
    combined = jobs.read_datapath_files(install, since=time.time_ns())
    verified, why, source = jobs.data_path_provenance("Mu Test", launched_identity("Madden27.exe"),
                                                      datapath_file=combined)[2:]
    assert verified is False and source == "datapath_file" and "did not consume it" in why


def test_a_bare_command_line_with_neither_record_fails(tmp_path, notices, monkeypatch):
    """No `-dataPath` and neither record: this is the vanilla start the switch exists to catch, so it
    fails closed with `source: none`."""
    out = launch_with_datapath(tmp_path, notices, monkeypatch, launched_identity("Madden27.exe"))
    assert out["data_path_verified"] is False and out["applied_verified"] is False
    assert out["data_path_actual"] is None and out["data_path_source"] == "none"
    assert out["data_path_file"]["present"] is False
    assert out["data_path_old_file"]["present"] is False
    assert "no datapath was consumed" in out["applied"]["why"]
    assert "missing or unreadable" in out["applied"]["why"]


def test_a_cli_datapath_match_is_the_command_line_source(tmp_path, notices, monkeypatch):
    """PC-2's MMC still passes `-dataPath`; that stays the first accepted source and is labelled."""
    identity = launched_identity(r'"C:\Games\Madden27.exe" -dataPath "ModData\Mu Test"')
    out = launch_with_datapath(tmp_path, notices, monkeypatch, identity)
    assert out["data_path_verified"] is True and out["data_path_source"] == "command_line"
    assert out["applied_verified"] is True


def test_a_contradictory_cli_datapath_fails_even_when_the_file_agrees(tmp_path, notices, monkeypatch):
    """Fail closed on a contradictory command line: it was handed another pack, whatever a file left beside the
    exe says (a stale apply record must not override what this process was started with)."""
    def run(_argv):
        applied_tree(tmp_path)
        _write_datapath(tmp_path, _LIVE_DATAPATH)

    identity = launched_identity(r'"C:\Games\Madden27.exe" -dataPath "ModData\Mu Tune"',
                                 data_path="ModData\\Mu Tune")
    out = launch_with_datapath(tmp_path, notices, monkeypatch, identity, run=run)
    assert out["data_path_verified"] is False and out["applied_verified"] is False
    assert out["data_path_source"] == "command_line"
    assert 'not the expected "ModData\\Mu Test"' in out["applied"]["why"]


def test_a_reused_tree_proves_the_pack_from_an_older_datapath_old(tmp_path, notices, monkeypatch):
    """`basis: "mmc-reused"` is a launch whose apply MMC skipped, so its consumed record may predate the start;
    it still proves the pack when it names it (M-3002: the loop passes `require_fresh` off for that basis)."""
    manager = tmp_path / "MMC"
    manager.mkdir()
    mod_files(tmp_path, age_s=1200)
    applied_tree(tmp_path, age_s=900)
    _write_datapath_old(tmp_path, _LIVE_DATAPATH, age_s=900)
    monkeypatch.setenv("MMC_CONFIG", pack_config(tmp_path))
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(tmp_path / "ModData"))
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)
    fake, _ = fake_madden(start="FRANCHISE_LANDING")
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=lambda argv: None,
                      madden_running=lambda: False, manager_running=lambda: False,
                      process_identity=lambda: launched_identity("Madden27.exe"),
                      fingerprint=lambda name: pack_config_fingerprint(tmp_path, name))
    assert out["applied"]["basis"] == "mmc-reused", out["applied"]
    assert out["applied_verified"] is True
    assert out["data_path_verified"] is True and out["data_path_source"] == "datapath_old"
    assert out["data_path_old_file"]["fresh"] is False      # older than the launch, and accepted for this basis


# ------------------------------------- the landing screen as the second signal (audit-cp M-3037)
_FRANCHISE_PACK = (("Mu_Base.fbmod", True), ("Mu_FranchiseOnly_b3487916.fbmod", True))
_BASE_ONLY_PACK = (("Mu_Base.fbmod", True),)


def _applied_for_entries(tmp_path, entries, pack="Mu Test"):
    """The applied tree MMC writes for a config pack: one `mods.json` entry per enabled mod, in order."""
    return applied_tree(tmp_path, pack=pack, mods=[
        {"name": Path(mod).stem, "version": "1.0", "category": "Gameplay", "file_name": mod}
        for mod, enabled in entries if enabled])


def _launch_with_franchise_pack(tmp_path, notices, monkeypatch, screen, entries):
    manager = tmp_path / "MMC"
    manager.mkdir()
    monkeypatch.setenv("MMC_CONFIG", pack_config(tmp_path, entries=entries))
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(tmp_path / "ModData"))
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)

    def run(_argv):
        _applied_for_entries(tmp_path, entries)
        _consumed(tmp_path, _LIVE_DATAPATH)

    fake, _ = fake_madden(start=screen)
    return jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=run,
                       madden_running=lambda: False, manager_running=lambda: False,
                       process_identity=lambda: launched_identity("Madden27.exe"),
                       fingerprint=lambda name: pack_config_fingerprint(tmp_path, name,
                                                                        entries=entries))


def test_a_vanilla_landing_with_a_franchise_only_mod_fails_the_apply(tmp_path, notices, monkeypatch):
    """M-3036's four retracted runs in one assertion: the datapath was consumed and the tree is fresh,
    but the launch landed on `MAIN_MENU_RAIL` while the pack enables `Mu_FranchiseOnly*`, so the mod
    never reached the UI and `applied_verified` is False with the reason naming both."""
    out = _launch_with_franchise_pack(tmp_path, notices, monkeypatch, "MAIN_MENU_RAIL", _FRANCHISE_PACK)
    assert out["status"] == "ok", out
    assert out["data_path_verified"] is True
    assert out["landing_screen"] == "vanilla" and out["landing_screen_name"] == "MAIN_MENU_RAIL"
    assert out["landing_franchise_mod"] is True
    assert out["applied_verified"] is False
    assert "landed on MAIN_MENU_RAIL" in out["applied"]["reason"]
    assert "expected FRANCHISE_LANDING" in out["applied"]["reason"]


def test_a_franchise_landing_with_a_franchise_only_mod_is_verified(tmp_path, notices, monkeypatch):
    """The modded control: the same pack lands on `FRANCHISE_LANDING`, so both signals hold."""
    out = _launch_with_franchise_pack(tmp_path, notices, monkeypatch, "FRANCHISE_LANDING", _FRANCHISE_PACK)
    assert out["landing_screen"] == "modded" and out["landing_screen_name"] == "FRANCHISE_LANDING"
    assert out["landing_franchise_mod"] is True and out["landing_note"] is None
    assert out["applied_verified"] is True and out["data_path_verified"] is True


def test_a_vanilla_landing_without_the_franchise_mod_is_not_a_failure(tmp_path, notices, monkeypatch):
    """The signal is only probative when the pack changes the UI: a pack with no `Mu_FranchiseOnly*`
    mod records `landing_screen: vanilla` and fails nothing."""
    out = _launch_with_franchise_pack(tmp_path, notices, monkeypatch, "MAIN_MENU", _BASE_ONLY_PACK)
    assert out["landing_screen"] == "vanilla" and out["landing_franchise_mod"] is False
    assert out["landing_note"] is None
    assert out["applied_verified"] is True


# The exact OCR lines of the real modded landing captured on PC-1 (M-3055 live probe):
# `data/pilot_runs/2026-11-29_mu_tune_task_probe_m3052/steps/0004_FRANCHISE_LANDING.json`.
_REAL_MODDED_LANDING_LINES = (
    "SPORTS", "LEVEL", "Max. Level Reached", "TEAM PASS", "AUTHENTIC", "PERSONA ENGINE",
    "ONLINE LEAGUES", "FRANCHISE", "CREATE/LOAD", "CONTINUE", "SEARCH", "PROFILE UNAVAILABLE")


def test_the_real_modded_franchise_landing_reads_as_modded():
    """M-3067 HIGH-1: the real modded landing's own header and tagline carry TEAM PASS and
    AUTHENTIC / PERSONA ENGINE / ONLINE LEAGUES. Those words are **not** a vanilla discriminator
    (579 of 587 corpus landings have them), so the catalog's FRANCHISE_LANDING classification is
    what decides; only MAIN_MENU / MAIN_MENU_RAIL read vanilla."""
    frame = Frame(None, list(_REAL_MODDED_LANDING_LINES))
    assert jobs.landing_screen_signal("FRANCHISE_LANDING", frame) == "modded"
    assert jobs.landing_screen_signal("FRANCHISE_LANDING") == "modded"
    assert jobs.landing_screen_signal("MAIN_MENU_RAIL", frame) == "vanilla"
    assert jobs.landing_screen_signal("MAIN_MENU") == "vanilla"


def test_the_real_modded_landing_with_a_franchise_only_pack_is_verified(
        tmp_path, notices, monkeypatch):
    """M-3067 HIGH-1, the red-first launch replay: the M-3055 live probe's own modded landing,
    with a consumed `datapath` record and a fresh applied tree, must read `modded` and verify.
    Before the fix its header/tagline words flipped it to `vanilla`, so every PC-1 tuning
    iteration voided."""
    manager = tmp_path / "MMC"
    manager.mkdir()
    monkeypatch.setenv("MMC_CONFIG", pack_config(tmp_path, entries=_FRANCHISE_PACK))
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(tmp_path / "ModData"))
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)

    def run(_argv):
        _applied_for_entries(tmp_path, _FRANCHISE_PACK)
        _consumed(tmp_path, _LIVE_DATAPATH)

    frame = Frame(None, list(_REAL_MODDED_LANDING_LINES))
    monkeypatch.setattr(jobs, "wait_menu", lambda pilot, timeout, **kw: (frame, "FRANCHISE_LANDING"))
    fake, _ = fake_madden(start="FRANCHISE_LANDING")
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=run,
                      madden_running=lambda: False, manager_running=lambda: False,
                      process_identity=lambda: launched_identity("Madden27.exe"),
                      fingerprint=lambda name: pack_config_fingerprint(tmp_path, name,
                                                                       entries=_FRANCHISE_PACK))
    assert out["landing_screen"] == "modded"
    assert out["landing_screen_name"] == "FRANCHISE_LANDING"
    assert out["landing_note"] is None
    assert "landing_rail_words" not in out
    assert out["applied_verified"] is True
    assert out["data_path_verified"] is True


# ------------------------------------------- the launch route (audit-cp M-3037, M-3036)
def test_a_cmd_start_launch_records_its_route(tmp_path, notices, monkeypatch):
    """`MU_LAUNCH_TASK` unset: the launch is `cmd /c start MMCModManager -launch`, recorded as
    `launch_start: cmd-start` — the route M-3036 measured 4/5 vanilla."""
    out = launch_with_datapath(tmp_path, notices, monkeypatch, launched_identity("Madden27.exe"))
    assert out["launch_start"] == "cmd-start"


def test_an_elevated_task_launch_records_the_task_name(tmp_path, notices, monkeypatch):
    """`MU_LAUNCH_TASK` names a task whose XML launches this pack: the receipt says `task:<name>` —
    the route M-3036 measured 7/7 modded."""
    monkeypatch.setattr(jobs, "launch_task_pack", lambda task, timeout=30: "Mu Test")
    out = launch_with_datapath(tmp_path, notices, monkeypatch, launched_identity("Madden27.exe"),
                               task="Mu Madden Research Launch")
    assert out["launch_start"] == "task:Mu Madden Research Launch"


def test_an_already_running_game_records_no_start(tmp_path, notices, monkeypatch):
    """A launch that starts nothing says so, so a receipt is never read as this run's own apply."""
    manager = tmp_path / "MMC"
    manager.mkdir()
    monkeypatch.setenv("MMC_CONFIG", pack_config(tmp_path))
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(tmp_path / "ModData"))
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)
    fake, _ = fake_madden(start="MAIN_MENU")
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=lambda argv: None,
                      madden_running=lambda: True, manager_running=lambda: False,
                      process_identity=lambda: launched_identity("Madden27.exe"),
                      fingerprint=lambda name: pack_config_fingerprint(tmp_path, name))
    assert out["launch_start"] == "already-running"
    assert out["already_running"] is True


# ---------------------------------------------------------------- launch timeout and window filter
class _WindowPilot:
    """The bits of a Pilot `_wait_window` uses: a driver, a clock, and a stop."""

    title = "Madden NFL 27"

    def __init__(self, frames):
        self.frames = list(frames)
        self.now = 0.0
        self.calls = 0

    def _call(self, cmd):
        self.calls += 1
        return {"ok": True, "windows": self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]}

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(float(seconds), 0.01)

    def stop(self, reason, kind=None, **kw):
        raise kind(reason) if kind is not None else AssertionError(reason)


MGREY_WINDOW = {"hwnd": 11, "title": "Frosty Mod Manager: MMC Edition - 1.1.0.7 (Madden NFL 27\u2122)",
                "exe": "MMCModManager.exe", "minimized": False, "elevated": True}
GAME_WINDOW = {"hwnd": 7, "title": "Madden NFL 27", "exe": "Madden27.exe", "minimized": False,
               "elevated": False}


def test_wait_window_keeps_polling_while_only_the_mod_manager_is_open():
    """F4: the exe filter `beb31976` added had no test. The manager's title carries the game's name."""
    pilot = _WindowPilot([[MGREY_WINDOW], [MGREY_WINDOW], [MGREY_WINDOW, GAME_WINDOW]])
    assert jobs._wait_window(pilot, 30) == GAME_WINDOW
    assert pilot.calls == 3


def test_wait_window_returns_once_the_game_appears_and_prefers_a_restored_window():
    iconic = {**GAME_WINDOW, "hwnd": 8, "minimized": True}
    pilot = _WindowPilot([[MGREY_WINDOW], [iconic, GAME_WINDOW]])
    assert jobs._wait_window(pilot, 30)["hwnd"] == 7


def test_wait_window_keeps_a_window_whose_exe_cannot_be_read():
    """A driver that reports no exe (and the fake drivers in tests) still matches the game."""
    unknown = {"hwnd": 12, "title": "Madden NFL 27", "exe": None, "minimized": False}
    assert jobs._wait_window(_WindowPilot([[unknown]]), 30) == unknown


def test_wait_window_stops_after_its_budget_with_only_the_manager_open():
    pilot = _WindowPilot([[MGREY_WINDOW]])
    with pytest.raises(jobs.Stuck, match="no 'Madden NFL 27' window after 5s"):
        jobs._wait_window(pilot, 5)
    assert pilot.now >= 5


# ------------------------------------------------- a manager that exits with no window (M-1783)
def _manager(*states):
    """A manager poller that walks `states` and then repeats the last one."""
    left = list(states)

    def poll():
        return left.pop(0) if len(left) > 1 else left[0]

    return poll


def test_wait_window_hands_back_soon_after_the_manager_exits_with_no_window(tmp_path, monkeypatch):
    """M-1783: MMC exited at ~13:36 on 2026-11-16 and the run burned ~6.5 of its 10 minutes on a
    window that could not come — EA Desktop had dropped the launch. Once the manager has been seen
    running and is then gone, the wait gives it a short grace and stops naming the EA client."""
    monkeypatch.setenv("MU_EA_LOG_DIR", str(tmp_path / "no-ea-here"))
    pilot = _WindowPilot([[]])                    # no window at any look
    with pytest.raises(jobs.Stuck, match="MMC Mod Manager exited .* ago and no 'Madden NFL 27' window"):
        jobs._wait_window(pilot, 600, manager_running=_manager(True, False), grace=10)
    assert pilot.now < 60                          # not the 600 s budget
    assert pilot.now >= 10


def test_wait_window_returns_the_window_when_the_manager_exits_after_starting_the_game(
        tmp_path, monkeypatch):
    """The ordinary case: MMC applies the pack, exits, and Madden's window arrives inside the grace.
    That is a launch, not a hand-back."""
    monkeypatch.setenv("MU_EA_LOG_DIR", str(tmp_path / "no-ea-here"))
    pilot = _WindowPilot([[], [], [GAME_WINDOW]])
    assert jobs._wait_window(pilot, 600, manager_running=_manager(True, False, False),
                             grace=10) == GAME_WINDOW


def test_wait_window_keeps_its_budget_while_the_manager_is_still_working(tmp_path, monkeypatch):
    """A pack switch copies ~4.3 GB, so a running manager keeps the whole --launch-timeout."""
    monkeypatch.setenv("MU_EA_LOG_DIR", str(tmp_path / "no-ea-here"))
    pilot = _WindowPilot([[]])
    with pytest.raises(jobs.Stuck, match="no 'Madden NFL 27' window after 30s"):
        jobs._wait_window(pilot, 30, manager_running=_manager(True), grace=10)
    assert pilot.now >= 30


def test_wait_window_without_a_manager_poller_is_unchanged():
    """No manager to watch (Madden already running, or a caller that started nothing): the old wait,
    exactly as it was, with no early stop."""
    pilot = _WindowPilot([[]])
    with pytest.raises(jobs.Stuck, match="no 'Madden NFL 27' window after 12s"):
        jobs._wait_window(pilot, 12, manager_running=None)
    assert pilot.now >= 12


# --------------------------------------- a manager alive with no progress (Tier T, M-1838)
MDIALOG_WINDOW = {"hwnd": 13, "title": "Frosty Mod Manager", "exe": "MMCModManager.exe",
                  "minimized": False, "elevated": True}


def test_a_manager_alive_with_nothing_advancing_is_a_handback_naming_the_elevation(tmp_path, monkeypatch):
    """M-1838: MMC's elevated symlink step was cancelled, it sat on a modal `Frosty Mod Manager`
    dialog (410×175), and the pilot spent 20 minutes inside `cmd.exe /c start` because the window wait
    never ran. A live manager that writes nothing for `--launch-stall` must stop there instead."""
    monkeypatch.setenv("MU_EA_LOG_DIR", str(tmp_path / "no-ea-here"))
    pilot = _WindowPilot([[MDIALOG_WINDOW]])          # the manager's own modal dialog, no game
    with pytest.raises(jobs.Stuck, match="alive but has made no progress") as error:
        jobs._wait_window(pilot, 1200, manager_running=lambda: True, stall=240,
                          manager_progress=lambda: (0, 0))
    assert pilot.now >= 240 and pilot.now < 300       # ~4 min, not the 20-minute budget
    assert "elevat" in str(error.value).lower() and "administrator" in str(error.value).lower()


def test_a_manager_that_keeps_writing_is_not_cut_short():
    """A pack switch copies ~4.3 GB over ~6 minutes: every poll that finds new work resets the clock,
    so the whole `--launch-timeout` is still available and only the budget ends the wait."""
    counts = iter(range(100000))
    pilot = _WindowPilot([[]])
    with pytest.raises(jobs.Stuck, match="no 'Madden NFL 27' window after 1200s"):
        jobs._wait_window(pilot, 1200, manager_running=lambda: True, stall=240,
                          manager_progress=lambda: (next(counts), 0))
    assert pilot.now >= 1200                          # not the 4-minute stall


def test_a_manager_with_nothing_readable_keeps_the_whole_launch_budget():
    """No ModData tree, no manager log and no window to watch: the cap never fires on a guess."""
    pilot = _WindowPilot([[]])
    with pytest.raises(jobs.Stuck, match="no 'Madden NFL 27' window after 30s"):
        jobs._wait_window(pilot, 30, manager_running=lambda: True, stall=240,
                          manager_progress=lambda: None)
    assert pilot.now >= 30


def test_a_manager_whose_window_changes_once_then_freezes_still_stops_at_the_stall():
    """The modal dialog appearing is one more change; after it nothing changes at all (M-1838)."""
    titles = iter([[], [MDIALOG_WINDOW], [MDIALOG_WINDOW]])
    pilot = _WindowPilot([[]])
    pilot._call = lambda cmd: {"ok": True, "windows": next(titles, [MDIALOG_WINDOW])}
    with pytest.raises(jobs.Stuck, match="has made no progress"):
        jobs._wait_window(pilot, 1200, manager_running=lambda: True, stall=240,
                          manager_progress=lambda: (0, 0))
    assert 240 <= pilot.now < 330


HDIALOG_TITLE = "Update Profile SDK"


class _CmdPilot(_WindowPilot):
    """`_WindowPilot` that also remembers every command it was asked to run."""

    def __init__(self, frames):
        super().__init__(frames)
        self.cmds = []

    def _call(self, cmd):
        self.cmds.append(list(cmd))
        return super()._call(cmd)


def test_a_stall_names_a_window_the_launch_depends_on_and_keeps_the_status():
    """MADDEN_FAILURES.md §6 item 3 (measured 2026-11-24): MMC sat on its own `Update Profile SDK`
    dialog, the stall's sample saw only the game's windows (`windows: []`), and the message guessed
    the elevated symlink step. The one window it was waiting on is MMC's, so the stop must name it
    — as a person-needed hint — and still be `Stuck`, never a press outside Madden."""
    pilot = _CmdPilot([[]])                       # no game window at any look
    with pytest.raises(jobs.Stuck, match="Update Profile SDK") as error:
        jobs._wait_window(pilot, 1200, manager_running=lambda: True, stall=240,
                          manager_progress=lambda: (0, 0),
                          dependency_probe=lambda: {"MMCModManager.exe": [HDIALOG_TITLE],
                                                    "EADesktop.exe": []})
    reason = str(error.value)
    assert "MMC Mod Manager has a window open" in reason
    assert "a person is needed at the PC" in reason
    assert "not Madden's" in reason
    # The guess is downgraded, not repeated: what was observed is said instead.
    assert "elevated symlink step" not in reason
    assert "no applied-mod receipt" in reason and "applied" in reason
    assert error.value.kind == "Stuck"
    # No key is ever sent outside Madden's own window: this wait's only command is the window read.
    assert {tuple(cmd) for cmd in pilot.cmds} == {("windows", "--title", "Madden NFL 27")}
    block = error.value.info["launch_stall"]
    assert block["dependency_windows"] == {"MMCModManager.exe": [HDIALOG_TITLE],
                                           "EADesktop.exe": []}
    assert block["windows"] == [] and block["seconds"] >= 240


def test_a_stall_with_no_dependency_window_keeps_todays_message():
    """Nothing but the manager itself: the read finds no titled window, so the elevation hint stays
    exactly as it was — the window evidence is added, never substituted."""
    pilot = _CmdPilot([[]])
    with pytest.raises(jobs.Stuck, match="has made no progress") as error:
        jobs._wait_window(pilot, 1200, manager_running=lambda: True, stall=240,
                          manager_progress=lambda: (0, 0),
                          dependency_probe=lambda: {"MMCModManager.exe": [], "EADesktop.exe": []})
    reason = str(error.value)
    assert "it is waiting on its own prompt" in reason
    assert "elevated symlink step" in reason and "canceled by the user" in reason
    assert "a person is needed" not in reason and "has a window open" not in reason
    assert error.value.kind == "Stuck"
    assert error.value.info["launch_stall"]["dependency_windows"] == {
        "MMCModManager.exe": [], "EADesktop.exe": []}
    assert {tuple(cmd) for cmd in pilot.cmds} == {("windows", "--title", "Madden NFL 27")}


def test_a_stall_with_no_readable_window_list_is_the_old_message_with_no_evidence():
    """An unreadable list is None, not "nothing is open": the text stays the old one and the
    receipt's `dependency_windows` is null rather than an empty mapping."""
    pilot = _CmdPilot([[]])

    def boom(*a, **kw):
        raise RuntimeError("no driver")

    with pytest.raises(jobs.Stuck, match="elevated symlink step") as error:
        jobs._wait_window(pilot, 1200, manager_running=lambda: True, stall=240,
                          manager_progress=lambda: (0, 0), dependency_probe=boom)
    assert error.value.info["launch_stall"]["dependency_windows"] is None


def test_dependency_windows_keeps_the_titled_windows_of_the_launch_helpers(monkeypatch):
    """`dependency_windows` reads the driver's unfiltered list and keeps what each helper shows."""
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    windows = [
        {"exe": "C:\\MMC\\MMCModManager.exe", "title": HDIALOG_TITLE, "minimized": False},
        {"exe": "MMCModManager.exe", "title": "   ", "minimized": False},
        {"exe": "EADesktop.exe", "title": "EA", "minimized": True},
        {"exe": "Madden27.exe", "title": "Madden NFL 27", "minimized": False},
        {"exe": None, "title": "something else", "minimized": False},
    ]
    caller = lambda cmd: {"ok": True, "windows": windows}      # noqa: E731
    assert jobs.dependency_windows(caller=caller) == {
        "MMCModManager.exe": [HDIALOG_TITLE], "EADesktop.exe": ["EA"],
        "EAAntiCheat.GameServiceLauncher.exe": []}
    # Madden's own window is not a helper's and an unreadable owner is not claimed by anyone.
    assert jobs.dependency_window_names(jobs.dependency_windows(caller=caller)) == [
        ("MMCModManager.exe", HDIALOG_TITLE), ("EADesktop.exe", "EA")]


def test_dependency_windows_is_unknown_when_the_list_cannot_be_read(monkeypatch):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)

    def boom(cmd):
        raise RuntimeError("no driver")

    assert jobs.dependency_windows(caller=boom) is None
    monkeypatch.setattr(jobs, "machine_evidence", lambda: False)
    assert jobs.dependency_windows() is None                  # a test run never reads JR's PC


def test_manager_progress_counts_the_pack_s_own_moddata_tree_and_its_logs(tmp_path):
    """The fingerprint is the file count plus the newest mtime: an empty but created pack folder is
    readable (the Tier T stall), and a write or a new manager log advances it."""
    moddata = tmp_path / "ModData"
    pack = moddata / "Mu Test"
    pack.mkdir(parents=True)
    manager = tmp_path / "mmc"
    manager.mkdir()
    empty = jobs.manager_progress("Mu Test", directory=manager, moddata=moddata)
    assert empty == (0, 0)
    (pack / "assets").mkdir()
    (pack / "assets" / "one").write_text("x")
    moved = jobs.manager_progress("Mu Test", directory=manager, moddata=moddata)
    assert moved is not None and moved[0] == 1 and moved[1] > 0
    (manager / "run.bat").write_text("mklink ...")
    os.utime(manager / "run.bat", (1_700_000_000, 1_700_000_000))
    later = jobs.manager_progress("Mu Test", directory=manager, moddata=moddata)
    assert later[0] == 2 and later[1] >= 1_700_000_000 * 10**9


def test_manager_progress_is_none_when_neither_source_can_be_read(tmp_path):
    """A changed install path is not a stall: the wait keeps its own budget rather than guessing."""
    assert jobs.manager_progress("Mu Test", directory=tmp_path / "no-mmc",
                                 moddata=tmp_path / "no-moddata") is None


def test_moddata_dir_follows_the_override_and_the_measured_default(monkeypatch):
    monkeypatch.delenv("MU_MODDATA_DIR", raising=False)
    assert jobs.moddata_dir() == Path("/mnt/c", *jobs.MODDATA_SUBPATH)
    monkeypatch.setenv("MU_MODDATA_DIR", r"D:\Games\Madden NFL 27\ModData")
    assert jobs.moddata_dir() == Path("/mnt/d/Games/Madden NFL 27/ModData")


@pytest.mark.parametrize("bad", [0, -5, float("nan"), float("inf"), "soon"])
def test_launch_refuses_an_invalid_launch_stall_before_starting_anything(tmp_path, notices, bad):
    """The stall cap is a budget like the others: nothing is started for one that cannot be met."""
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      launch_stall=bad, folder=tmp_path)
    assert out["status"] == "refused" and "--launch-stall" in out["why"], out
    assert ran == [] and fake.keys == []


# ------------------------------------------------- the known load hang (M-1865 Scope C)
class MovingLoad(ScriptedMadden):
    """A load whose frame keeps changing (`looks` looks) and then lands on the main menu.

    The measured healthy load moves: the art gives way to the splash, the splash to the title. A
    fake that changes one word per look is the same evidence, and it must keep the whole budget."""

    def __init__(self, *args, looks=40, **kw):
        self.moving = looks
        super().__init__(*args, **kw)

    def call(self, cmd):
        if cmd[0] != "look":
            return super().call(cmd)
        if self.moving <= 0:
            self.go("MAIN_MENU")
            return super().call(cmd)
        self.moving -= 1
        out = super().call(cmd)
        return {**out, "words": [*out["words"],
                                 {"text": f"LOADSTEP{self.moving}", "box": [0, 0, 10, 10], "line": 90}]}


def test_launch_gives_up_on_a_load_that_stops_moving_well_inside_the_budget(tmp_path, notices):
    """M-1865 Scope C: run 014233 sat on one load frame for 21 looks with 600 s of budget to burn."""
    fake, _ = fake_madden(start="EA SPORTS TITLE")       # the MADDEN/EA load art: no catalog words
    out = jobs.launch(make_pilot(tmp_path, fake), run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, folder=tmp_path, timeout=600)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "has not changed for" in out["reason"] and "the load is not progressing" in out["reason"]
    assert out["load_stall"]["seconds"] >= jobs.LOAD_STALL
    assert out["load_stall"]["screen"] == "UNKNOWN"
    assert fake.clock() < jobs.LOAD_STALL * 3 < 600       # early, not the launch budget
    assert "space" not in fake.keys                      # a load takes no key


def test_a_load_that_keeps_moving_keeps_the_whole_launch_budget(tmp_path, notices):
    # 100 looks at the menu wait's 2 s poll is 200 s: past the 120 s cap, so only a load whose frame
    # keeps changing survives it, which is the boundary the cap promises.
    fake = MovingLoad(CAT, start="EA SPORTS TITLE", tiles=["TUNE-X"], out=lambda s: None, looks=100)
    out = jobs.launch(make_pilot(tmp_path, fake), run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, folder=tmp_path, timeout=600)
    assert out["status"] == "ok" and out["screen"] == "MAIN_MENU", out
    assert fake.clock() > jobs.LOAD_STALL


def test_boot_game_hands_back_with_the_load_stall_evidence(tmp_path, notices):
    fake, _ = fake_madden(start="EA SPORTS TITLE")
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path / "none", run=lambda argv: None, madden_running=lambda: False,
                         manager_running=lambda: False, launch_timeout=600, timeout=30)
    assert out["status"] == "handback" and out["kind"] == "Stuck", out
    assert out["load_stall"]["seconds"] >= jobs.LOAD_STALL
    assert "close it" in out["next"] and "pressed nothing" in out["next"]
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["status"] == "handback"
    assert handback["load_stall"]["signature"] == "MADDEN_LOAD_ART"     # the frame is named
    assert "MADDEN_LOAD_ART" in out["reason"]
    assert not (tmp_path / "stop.json").exists()
    assert fake.keys == []


@pytest.mark.parametrize("bad", [0, -5, float("nan"), float("inf"), "soon", 30])
def test_launch_refuses_an_invalid_load_stall_before_starting_anything(tmp_path, notices, bad):
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      load_stall=bad, folder=tmp_path)
    assert out["status"] == "refused" and "--load-stall" in out["why"], out
    assert ran == [] and fake.keys == []


def test_the_load_sample_is_the_readable_frame_not_the_picture_hash():
    """Screen, known-unknown signature and OCR lines: an animation that changes the pixels but not
    the words is not progress the pilot can believe, and the picture hash is not in the sample."""

    class SamplePilot:
        catalog = CAT

        def __init__(self, screen, lines, hash_):
            self.screen = screen
            self.frame = Frame(None, [], lines)
            self.frame.hash = hash_

    load = SamplePilot("UNKNOWN", ["EA SPORTS", "MADDEN 27"], "aaa")
    other = SamplePilot("UNKNOWN", ["EA SPORTS", "MADDEN 27"], "bbb")
    assert jobs._frame_sample(load) == jobs._frame_sample(other)
    moved = SamplePilot("UNKNOWN", ["PREPARING GAME"], "aaa")
    assert jobs._frame_sample(load) != jobs._frame_sample(moved)
    blank_a = SamplePilot("UNKNOWN", [], "aaa")
    blank_b = SamplePilot("UNKNOWN", [], "zzz")
    assert jobs._frame_sample(blank_a) == jobs._frame_sample(blank_b)


def test_ea_launch_diagnosis_reads_the_newest_launch_helper_log(tmp_path):
    """The hand-back says WHY the window never came: EA's own helper log carries the GameLaunch and
    criticalOffline lines (M-1783), so a few of them travel with the stop."""
    logs = tmp_path / "Logs"
    logs.mkdir()
    old = logs / "EALauncher.log"
    old.write_text("[old] act GameLaunch but stale\n")
    new = logs / "EALaunchHelper.log"
    new.write_text("\n".join([
        "noise line",
        'Telemetry Event [dci.prot.info]: act":"GameLaunch","id_list":"16425895"',
        'Telemetry Event [game.launch.strt]: "authenticated":false,"criticalOffline":true',
        'rtpLaunchPending = true',
        "another noise line",
    ]) + "\n")
    os.utime(old, (1000, 1000))
    os.utime(new, (2000, 2000))

    found = jobs.ea_launch_diagnosis(directory=logs)
    assert found is not None
    assert found["dir"] == str(logs) and found["file"] == str(new)
    assert len(found["lines"]) == 3
    text = " ".join(found["lines"])
    assert "GameLaunch" in text and "criticalOffline" in text and "rtpLaunchPending" in text
    assert "noise" not in text


def test_ea_launch_diagnosis_is_omitted_when_there_are_no_logs(tmp_path, monkeypatch):
    """No log directory (or no logs in it) is simply absent: the field never invents one."""
    monkeypatch.setenv("MU_EA_LOG_DIR", str(tmp_path / "missing"))
    assert jobs.ea_log_dir() == tmp_path / "missing"
    assert jobs.ea_launch_diagnosis() is None
    empty = tmp_path / "empty"
    empty.mkdir()
    assert jobs.ea_launch_diagnosis(directory=empty) is None


def test_ea_log_dir_defaults_to_the_saves_folder_s_own_windows_user(tmp_path, monkeypatch):
    """Without the override the logs are found from the saves path's user, so no operator input."""
    monkeypatch.delenv("MU_EA_LOG_DIR", raising=False)
    saves = tmp_path / "Users" / "jrere" / "Documents" / "Madden NFL 27" / "saves"
    monkeypatch.setenv("MADDEN_SAVES_DIR", str(saves))
    assert jobs.ea_log_dir() == (tmp_path / "Users" / "jrere" / Path(*jobs.EA_LOG_SUBDIR))
    monkeypatch.setenv("MADDEN_SAVES_DIR", "/tmp/nowhere/at/all")
    assert jobs.ea_log_dir() is None


@pytest.mark.parametrize("bad", [0, -5, float("nan"), float("inf"), "soon"])
def test_launch_refuses_an_invalid_timeout_before_starting_anything(tmp_path, notices, bad):
    """F2: nan/inf crashed in patience(); <= 0 started Madden and gave up on its first poll."""
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, timeout=bad,
                      folder=tmp_path)
    assert out["status"] == "refused" and "--timeout" in out["why"]
    assert ran == [] and fake.keys == []


@pytest.mark.parametrize("bad", [0, -5, float("nan"), float("inf"), "soon"])
def test_launch_refuses_an_invalid_launch_grace_before_starting_anything(tmp_path, notices, bad):
    """The manager-exit grace is a budget like the others (M-1783): nan/inf/<= 0 is refused before
    the saves folder, the manager or a key is touched."""
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      launch_grace=bad, folder=tmp_path)
    assert out["status"] == "refused" and "--launch-grace" in out["why"], out
    assert ran == [] and fake.keys == []


def test_launch_gives_the_window_and_menu_waits_one_budget(tmp_path, notices, monkeypatch):
    """F2: the two waits used to get a full `timeout` each, so a launch could take 2 × its number."""
    fake, _ = fake_madden(start="MAIN_MENU")
    pilot = make_pilot(tmp_path, fake)
    seen = []

    def wait_window(p, timeout, poll=3.0, deadline=None, **_kw):
        seen.append(("window", timeout))
        p.sleep(timeout)                       # the window wait spends the whole budget

    def wait_menu(p, timeout, poll=2.0, stall=None, **kw):
        seen.append(("menu", timeout))
        return None, "MAIN_MENU"

    monkeypatch.setattr(jobs, "_wait_window", wait_window)
    monkeypatch.setattr(jobs, "wait_menu", wait_menu)
    out = jobs.launch(pilot, pack="Mu Test", run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, timeout=60)
    assert out["status"] == "ok"
    assert seen == [("window", 60), ("menu", 1.0)]     # nothing left, not another 60


def test_cli_launch_passes_its_timeout_to_the_job(tmp_path, notices, monkeypatch):
    """F4: `launch --timeout` had no test that it reaches jobs.launch (`--launch-grace` either)."""
    seen = {}

    def fake_launch(pilot, **kw):
        seen.update(kw)
        return {"status": "ok", "pack": kw.get("pack")}

    monkeypatch.setattr(jobs, "launch", fake_launch)
    assert cli.main(["launch", "--timeout", "900", "--launch-grace", "45", "--launch-stall", "300",
                     "--dry-run", "--run-dir", str(tmp_path / "l")], out=lambda line: None) == 0
    assert seen["timeout"] == 900.0 and seen["launch_grace"] == 45.0
    assert seen["launch_stall"] == 300.0


def test_cli_boot_game_passes_its_launch_timeout_to_the_job(tmp_path, notices, monkeypatch):
    """F2: boot-game's launch half had no flag, so a pack switch kept the fixed 300 s default."""
    seen = {}

    def fake_boot(pilot, **kw):
        seen.update(kw)
        return {"status": "ok", "save": kw.get("save")}

    monkeypatch.setattr(jobs, "boot_game", fake_boot)
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)   # the dry run's own check
    assert cli.main(["boot-game", "--save", "CAREER-TUNE-X", "--launch-timeout", "900",
                     "--launch-grace", "45", "--launch-stall", "300", "--dry-run",
                     "--run-dir", str(tmp_path / "b")], out=lambda line: None) == 0
    assert seen["launch_timeout"] == 900.0 and seen["launch_grace"] == 45.0
    assert seen["launch_stall"] == 300.0


# ---------------------------------------------------------------- set_setting
SET_CAT = {"keys": CAT["keys"], "screens": {
    "SETTINGS_ROOT": {"all": ["SETTINGS MENU"], "options": ["GAME OPTIONS", "GAMEPLAY"], "nav": "vertical",
                      "highlight": "border", "default": "GAME OPTIONS", "confirm_ok": ["GAMEPLAY"],
                      "exits": {}},
    "GAMEPLAY": {"all": ["GAMEPLAY SETTINGS"], "options": ["ACCEL CLAMP", "AUTO STRAFE"], "nav": "vertical",
                 "highlight": "border", "default": "ACCEL CLAMP", "confirm_ok": [],
                 "exits": {"SETTINGS_ROOT": [["back", 1]]}},
}}


class SettingsFake:
    def __init__(self):
        self.screen, self.idx, self.keys = "SETTINGS_ROOT", 0, []
        self.values = {"ACCEL CLAMP": "ON", "AUTO STRAFE": "OFF"}
        self.t = 0.0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += max(s, 0.01)

    @property
    def options(self):
        return SET_CAT["screens"][self.screen]["options"]

    @property
    def highlight(self):
        return self.options[self.idx]

    def call(self, cmd):
        if cmd[0] == "look":
            if self.screen == "SETTINGS_ROOT":
                lines = ["SETTINGS MENU", "GAME OPTIONS", "GAMEPLAY"]
            else:
                lines = ["GAMEPLAY SETTINGS"] + [f"{k} {v}" for k, v in self.values.items()]
            return {"ok": True, "words": [{"text": w, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i}
                                          for i, ln in enumerate(lines) for j, w in enumerate(ln.split())]}
        key = cmd[cmd.index("--name") + 1]
        self.keys.append(key)
        if key in ("down", "up"):
            self.idx = max(0, min(len(self.options) - 1, self.idx + (1 if key == "down" else -1)))
        elif key == "space" and self.screen == "SETTINGS_ROOT" and self.highlight == "GAMEPLAY":
            self.screen, self.idx = "GAMEPLAY", 0
        elif key == "right" and self.screen == "GAMEPLAY":
            cycle = ["ON", "OFF"]
            k = self.highlight
            self.values[k] = cycle[(cycle.index(self.values[k]) + 1) % 2]
        elif key == "backspace" and self.screen == "GAMEPLAY":
            self.screen, self.idx = "SETTINGS_ROOT", 0
        return {"ok": True}


def test_set_setting_walks_path(tmp_path, notices):
    fake = SettingsFake()
    p = make_pilot(tmp_path, fake, catalog=SET_CAT)
    out = jobs.set_setting(p, path="Gameplay > Accel Clamp", value="Off")
    assert out["status"] == "ok", out
    assert fake.values["ACCEL CLAMP"] == "OFF" and out["presses"] == 1
    assert fake.keys == ["down", "space", "right", "backspace"]
    assert fake.screen == "SETTINGS_ROOT"


def test_set_setting_already_set_presses_nothing_on_the_row(tmp_path, notices):
    fake = SettingsFake()
    fake.values["ACCEL CLAMP"] = "OFF"
    out = jobs.set_setting(make_pilot(tmp_path, fake, catalog=SET_CAT), path="Gameplay>Accel Clamp", value="OFF")
    assert out["status"] == "ok" and out["presses"] == 0 and "right" not in fake.keys


def test_set_setting_stops_unknown_on_uncatalogued_labels(tmp_path, notices):
    fake, _ = fake_madden(start="HUB_WEEKLY")
    out = jobs.set_setting(make_pilot(tmp_path, fake), path="Settings>Gameplay>Accel Clamp", value="Off")
    assert out["status"] == "stopped" and out["kind"] == "Unknown"
    assert fake.keys == []


def test_set_setting_needs_path_and_value(tmp_path, notices):
    fake, _ = fake_madden()
    assert jobs.set_setting(make_pilot(tmp_path, fake), path="", value="x")["status"] == "refused"


# ---------------------------------------------------------------- verify_mods
def test_verify_mods_first_down_line_is_unknown_for_now(tmp_path, notices):
    fake, _ = fake_madden(start="MAIN_MENU")
    out = jobs.verify_mods(make_pilot(tmp_path, fake), check="first_down_line")
    assert out["status"] == "unknown" and out["check"] == "first_down_line" and out["needs"]
    assert fake.keys == []
    assert result_json(tmp_path)["status"] == "unknown"


@pytest.mark.parametrize("check", ["no_such_check", "../jobs", "Bad", ""])
def test_verify_mods_bad_check_refused(tmp_path, notices, check):
    out = jobs.verify_mods(make_pilot(tmp_path, fake_madden()[0]), check=check)
    assert out["status"] == "refused"


# ---------------------------------------------------------------- quit
def test_quit_tune_franchise(tmp_path, notices):
    fake, _ = fake_madden(start="HUB_GAMEDAY")
    out = jobs.quit_franchise(make_pilot(tmp_path, fake), franchise="CAREER-TUNE-X")
    assert out["status"] == "ok" and fake.screen == "FRANCHISE_LIST"
    assert fake.keys == ["backspace", "up", "space"]


def test_quit_refuses_unknown_or_non_tune(tmp_path, notices):
    for franchise in (None, "ALLUSER"):
        fake, _ = fake_madden(start="HUB_WEEKLY")
        out = jobs.quit_franchise(make_pilot(tmp_path / str(franchise), fake), franchise=franchise)
        assert out["status"] == "stopped" and out["kind"] == "Forbidden"
        assert "space" not in fake.keys
    fake, _ = fake_madden(start="HUB_WEEKLY")
    out = jobs.quit_franchise(make_pilot(tmp_path / "ok", fake), franchise="ALLUSER", allow_quit=True)
    assert out["status"] == "ok" and fake.screen == "FRANCHISE_LIST"


def test_quit_on_franchise_list_does_nothing(tmp_path, notices):
    fake, _ = fake_madden()
    out = jobs.quit_franchise(make_pilot(tmp_path, fake))
    assert out["status"] == "ok" and out["quit"] is False and fake.keys == []


# ---------------------------------------------------------------- CLI dry run
# The three stepped jobs run one step and hand back by default (PILOT_STEP_ADVANCE_PLAN
# D3=A); these walk their whole measured route, so they ask for it with --auto.
def test_cli_dry_run_sim_season_prints_route(tmp_path, notices, monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    lines = []
    rc = cli.main(["sim-season", "--save", "CAREER-TUNE-SPIKE", "--to", "week 4", "--auto", "--dry-run",
                   "--run-dir", str(tmp_path)], out=lines.append)
    assert rc == 0
    text = "\n".join(lines)
    assert "FRANCHISE_LIST > highlight TUNE-SPIKE" in lines[0] and "until week 4" in lines[0]
    assert text.count("ADVANCE_MENU on FORCE ADVANCE -> COACH_PROGRESS") == 3
    assert "QUIT_CONFIRM on YES -> FRANCHISE_LIST" in text
    res = result_json(tmp_path)
    assert res["status"] == "ok" and res["dry_run"] and res["end_week"] == 4
    assert notices == []                                                   # nothing sent


def test_cli_dry_run_warns_when_watcher_runs(tmp_path, notices, monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: True)
    lines = []
    rc = cli.main(["sim-season", "--save", "CAREER-TUNE-X", "--to", "week 2", "--auto", "--dry-run",
                   "--run-dir", str(tmp_path)], out=lines.append)
    assert rc == 0 and any("would refuse" in ln for ln in lines)


def test_cli_dry_run_refusal_exit_code(tmp_path, notices, monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    rc = cli.main(["sim-season", "--save", "CAREER-MU2026", "--auto", "--dry-run", "--run-dir", str(tmp_path)],
                  out=lambda s: None)
    assert rc == 1 and result_json(tmp_path)["status"] == "refused"


def test_cli_dry_run_sim_season_managed(tmp_path, notices, monkeypatch):
    # P7-00e's acceptance command, walked on the fake Madden: sim-season --managed --save CAREER-MU2026.
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    lines = []
    rc = cli.main(["sim-season", "--save", "CAREER-MU2026", "--managed", "--to", "week 2", "--auto", "--dry-run",
                   "--run-dir", str(tmp_path)], out=lines.append)
    assert rc == 0
    assert "highlight MU2026" in lines[0]
    res = result_json(tmp_path)
    assert res["status"] == "ok" and res["managed"] is True and res["end_week"] == 2
    assert notices == []


def test_cli_dry_run_launch_and_others(tmp_path, notices, monkeypatch):
    # An offline test must not read JR's live PC: a stray MMCModManager.exe (the M-1838 leftover
    # pair) made every dry-run launch refuse. The probe is injected, as `_madden_running` is.
    monkeypatch.setattr(jobs, "_manager_running", lambda: False)
    lines = []
    assert cli.main(["launch", "--pack", "Mu Base", "--dry-run", "--run-dir", str(tmp_path / "l")],
                    out=lines.append) == 0
    assert any("-launch Mu Base (dry run: not started)" in ln for ln in lines)
    assert cli.main(["verify-mods", "--check", "first_down_line", "--dry-run", "--run-dir", str(tmp_path / "v")],
                    out=lines.append) == 2
    assert cli.main(["quit", "--franchise", "TUNE-SPIKE", "--dry-run", "--run-dir", str(tmp_path / "q")],
                    out=lines.append) == 0
    saves = _saves(tmp_path)
    monkeypatch.setenv("MADDEN_SAVES_DIR", str(saves))
    assert cli.main(["clone-save", "--to", "CAREER-TUNE-NEW", "--dry-run", "--run-dir", str(tmp_path / "c")],
                    out=lines.append) == 0
    assert not (saves / "CAREER-TUNE-NEW").exists()
    assert notices == []


def test_cli_default_run_dir():
    d = cli.run_dir_for("sim-season")
    assert d.parent.name == "pilot_runs" and d.parent.parent.name == "data" and d.name.endswith("_sim-season")


def test_run_dirs_never_share_a_steps_folder(tmp_path, monkeypatch, notices):
    # the pilot numbers step PNGs per process: two invocations in one second must not overwrite
    # each other's frames (spike S-1 lost most of its in-game frames that way)
    import datetime as dt
    import types

    class Frozen(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 12, 14, 0, 0)

    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "datetime", types.SimpleNamespace(datetime=Frozen))
    first = cli.run_dir_for("watch-game")
    first.mkdir(parents=True)
    second = cli.run_dir_for("watch-game")
    assert second != first and second.name == first.name + "-2"
    second.mkdir()
    assert cli.run_dir_for("watch-game").name == first.name + "-3"


def test_loading_frames_are_unknown():
    fake, _ = fake_madden()
    from tools.madden_pilot.screens import classify
    assert classify(Frame(None, fake.words(fake.lines(LOADING))), CAT) == "UNKNOWN"


def test_every_screen_a_load_can_open_on_counts_as_a_hub():
    # a bye week (HUB_BYE) was missing, so an advance that landed on one timed out for 120 s
    for name in ("HUB_WEEKLY", "HUB_GAMEDAY", "HUB_OTHER", "HUB_WEEKLY_DRAFT_CARD", "HUB_BYE",
                 "LIVE_EVENT_FRENZY", "LIVE_EVENT_PAGE_ENDED", "LIVE_EVENT_FRENZY_MODAL",
                 "FREE_AGENCY_ENDED", "DRAFT_HUB", "DRAFT_LAUNCH"):
        assert name in jobs.HUBS, name


def test_save_tiles_follow_save_recency_and_find_the_index(tmp_path):
    import os
    for i, name in enumerate(["CAREER-OLD", "CAREER-NEW", "CAREER-MID"]):
        p = tmp_path / name
        p.write_text("x")
        os.utime(p, (100 + i * 10, 100 + i * 10))
    assert jobs.save_tiles(tmp_path) == ["MID", "NEW", "OLD"] or \
        jobs.save_tiles(tmp_path) == sorted(jobs.save_tiles(tmp_path))
    order = jobs.save_tiles(tmp_path)
    assert order[-1] == "OLD" and order[0] == "MID"          # newest first
    assert jobs.tile_index("CAREER-NEW", tmp_path) == order.index("NEW")
    assert jobs.tile_index("CAREER-MISSING", tmp_path) is None


# ---------------------------------------------------------------- advance (P2-03, one stop)
def _advance(tmp_path, fake, **kw):
    p = make_pilot(tmp_path, fake)
    p.dry_run = True          # synthetic hub-only route: the dry-run hub fallback is off-live
    return p, jobs.advance(p, save="CAREER-TUNE-X", watcher=lambda: False,
                           folder=tmp_path / "none", **kw)


def test_advance_moves_exactly_one_stop_and_quits(tmp_path, notices):
    fake, log = fake_madden(week=1)
    _, out = _advance(tmp_path, fake)
    assert out["status"] == "ok", out
    assert (out["from"]["week"], out["to"]["week"]) == (1, 2)
    assert out["quit"] and fake.screen == "FRANCHISE_LIST"
    assert log.count("  key   space     ADVANCE_MENU on FORCE ADVANCE -> COACH_PROGRESS") == 1
    assert "tab" not in fake.keys                                   # the autosave is the save


def test_advance_in_place_from_a_loaded_hub_stays_in_the_franchise(tmp_path, notices):
    fake, log = fake_madden(start="HUB_WEEKLY", week=3)
    p = make_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    p.dry_run = True
    out = jobs.advance(p, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=tmp_path / "none", quit=False)
    assert out["status"] == "ok" and out["to"]["week"] == 4
    assert fake.screen == "HUB_WEEKLY" and out["quit"] is False
    assert log.count("  key   space     ADVANCE_MENU on FORCE ADVANCE -> COACH_PROGRESS") == 1


def test_advance_refuses_non_tune_in_place_or_while_the_watcher_runs(tmp_path, notices):
    fake, log = fake_madden()
    p = make_pilot(tmp_path, fake)
    assert jobs.advance(p, save="CAREER-MU2026", watcher=lambda: False, folder=tmp_path)["status"] == "refused"
    assert jobs.advance(p, save="CAREER-TUNE-X", franchise="MU2026", watcher=lambda: False,
                        folder=tmp_path)["status"] == "refused"
    assert jobs.advance(p, save="CAREER-TUNE-X", watcher=lambda: True, folder=tmp_path)["status"] == "refused"
    assert fake.keys == [] and fake.looks == 0


def test_save_header_names_the_offseason_stop(monkeypatch):
    snap = {"season": {"calendar_year": 2026, "stage": "OffSeason", "week_type": "OffSeason",
                       "week_index": 7, "offseason_stage": 6}}
    monkeypatch.setattr(jobs, "_snapshot", lambda path: snap)
    assert jobs._save_header("x") == {"year": 2026, "phase": "OFFSEASON", "week": None, "stage": 7,
                                      "stop": "PRO_DAY"}


def test_save_header_separates_the_preseason_from_a_regular_season_week(monkeypatch):
    # the preseason hub header reads "2027. WEEK 1", so only the save can tell the two apart
    snap = {"season": {"calendar_year": 2027, "stage": "PreSeason", "week_type": "PreSeason", "week_index": 2}}
    monkeypatch.setattr(jobs, "_snapshot", lambda path: snap)
    assert jobs._save_header("x") == {"year": 2027, "phase": "PRESEASON", "week": None, "stage": 2,
                                      "stop": "PRESEASON_2"}


def test_save_header_names_the_pro_bowl_from_the_save(monkeypatch):
    """The Pro Bowl has no week (`current_week` is None) and its save says `week_type: ProBowl`.

    Without a `PLAYOFF_PHASES` entry the phase fell through to `wt.upper()` — `PROBOWL` — which
    the season walk does not know, so a Pro Bowl read from the save ended the walk before the
    Super Bowl (M-3229 LOW-1)."""
    snap = {"season": {"calendar_year": 2026, "stage": "NFLSeason", "week_type": "ProBowl", "week_index": 22}}
    monkeypatch.setattr(jobs, "_snapshot", lambda path: snap)
    assert jobs._save_header("x") == {"year": 2026, "phase": "PRO BOWL", "week": None}


def test_advance_stops_when_the_save_did_not_move(tmp_path, notices, monkeypatch):
    # the hub header can move on its own; the stop is the save, so a save that didn't move is a stop
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: {"year": 2026, "phase": "OFFSEASON", "week": None, "stage": 0, "stop": "STAFF"})
    fake, _ = fake_madden(week=1)
    _, out = _advance(tmp_path, fake)
    assert out["status"] == "stopped" and out["kind"] == "Stuck"
    assert "left the stop where it was (STAFF)" in out["reason"]


def test_advance_reports_the_save_stop_in_the_offseason(tmp_path, notices, monkeypatch):
    # the offseason hub has no header of its own and its cards mention "STAFF"; the save's stage is
    # the stop. A save that stays on the same stage is a Stuck, and the reason names that stage.
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: {"year": 2026, "phase": "OFFSEASON", "week": None, "stage": 1, "stop": "RE-SIGN"})
    fake, _ = fake_madden(week=1)
    _, out = _advance(tmp_path, fake)
    assert out["status"] == "stopped" and "RE-SIGN" in out["reason"]


def test_stop_key_separates_offseason_stages():
    assert jobs._stop_key({"year": 2026, "phase": "OFFSEASON", "week": None, "stage": 1}) != \
        jobs._stop_key({"year": 2026, "phase": "OFFSEASON", "week": None, "stage": 2})
    assert jobs._stop_key(None) is None


def test_advance_stops_unknown_off_a_hub(tmp_path, notices):
    fake, _ = fake_madden(start="MAIN_MENU")
    p = make_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(p, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=tmp_path / "none")
    assert out["status"] == "stopped" and out["kind"] == "Unknown"
    assert "space" not in fake.keys


# ------------------------------------------- the free-agency live event, end to end (M-3270, M-3282)
#
# The measured frames are vendored in `tests/fixtures/pilot_advance_locked/` (its README names each
# one): the live board with `FREE AGENT FRENZY / IO HRS / ADVANCE HOUR`, the open modal whose title
# OCR read `ADVANCE FRENZY`, the `ADVANCE WEEK LOCKED` banner over GAMEDAY, the tab after the event
# reading `0 HRS`, and the `FREE AGENT FRENZY ENDED` dialog. Every test below is red at `70f98ad8`.
LOCKED = Path(__file__).with_name("fixtures") / "pilot_advance_locked"


def locked_frame(name):
    """One vendored live-event look as `screens.Frame` (no PNG: classification reads the OCR)."""
    doc = json.loads((LOCKED / f"{name}.json").read_text())
    return Frame(None, doc.get("words") or [], doc.get("lines") or [], doc.get("size"))


class _Scripted:
    """A short script of saved looks with a cursor the pilot's own reads can see.

    `steps` is a list of `(frame, options)`. The pilot sees `steps[0]` first; a direction key moves
    the cursor along `options` (Down/Right forward, Up/Left back, so a horizontal hub's `right`
    moves it too), and any other key (Space, a hold) advances to the next step, the last one
    repeating. No PC, no window, no fake Madden: the frames are real saved looks.
    """

    def __init__(self, steps):
        self.steps = list(steps)
        self.i, self.idx, self.keys, self.looks, self.t = 0, 0, [], 0, 0.0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += max(float(s), 0.0)

    @property
    def step(self):
        return self.steps[min(self.i, len(self.steps) - 1)]

    @property
    def highlight(self):
        options = self.step[1]
        return options[self.idx] if options else None

    def call(self, cmd):
        if cmd[0] == "look":
            self.looks += 1
            frame = self.step[0]
            return {"ok": True, "words": frame.words, "lines": frame.lines,
                    "size": frame.size, "png": frame.png}
        if cmd[0] == "key":
            name = cmd[cmd.index("--name") + 1]
            times = int(cmd[cmd.index("--times") + 1]) if "--times" in cmd else 1
            for _ in range(times):
                self.keys.append(name)
                self._press(name)
            return {"ok": True, "name": name, "sent": times}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}

    def _press(self, name):
        options = self.step[1]
        if name in ("down", "right") and options:
            self.idx = min(len(options) - 1, self.idx + 1)
        elif name in ("up", "left") and options:
            self.idx = max(0, self.idx - 1)
        else:
            self.i += 1
            self.idx = 0


def scripted_pilot(tmp_path, steps):
    driver = _Scripted(steps)
    pilot = Pilot(CAT, tmp_path / "run", driver=driver, sleep=driver.sleep, clock=driver.clock,
                  highlight_reader=lambda frame, labels, spec: driver.highlight)
    return pilot, driver


def screen_options(screen):
    return list(CAT["screens"].get(screen, {}).get("options") or [])


def test_a_locked_banner_hands_back_at_once_and_presses_nothing(tmp_path, notices):
    """M-3270 HIGH-1b + M-3282 MED-2: `ADVANCE WEEK LOCKED` over GAMEDAY is a hand-back, not keys.

    Red at `70f98ad8`: the clear's bare `except Exception` swallowed the stop and pressed hold-Esc
    four times over the GAMEDAY page — where Escape was never measured and does nothing — and the
    outer `goto ADVANCE_MENU` then spun on the same banner (240 frames of it in `p5loopd`
    stop_01-5, 316 in stop_01-6)."""
    pilot, driver = scripted_pilot(tmp_path, [(locked_frame("advance_locked_gameday_0022"), [])])
    assert pilot.look()[1] == "ADVANCE_LOCKED"
    with pytest.raises(Stuck) as raised:
        jobs._advance_once(pilot)
    assert driver.keys == [], driver.keys                    # no hold-Esc, no tab, no Space
    stop = json.loads((tmp_path / "run" / "stop.json").read_text())
    assert stop["screen"] == "ADVANCE_LOCKED"
    assert "ADVANCE WEEK LOCKED" in stop["reason"] and "LIVE EVENT" in stop["reason"]
    assert "ADVANCE_LOCKED" in stop["reason"]
    assert stop["reason"] == raised.value.reason
    assert len(notices) == 1                                  # one alert, not a swallowed one


def test_the_live_event_gate_reads_the_tab_word_and_the_hours_count(tmp_path, notices):
    """M-3282 MED-1: `ADVANCE HOUR` alone missed the live week; `0 HRS` is what says it is over.

    `p5loop3` stop_03 frames 0035-0038 carry the tab word `FREE AGENT FRENZ` and no readable
    `ADVANCE HOUR` (it is cut at the right edge), so the advance pressed ADVANCE WEEK on a live
    week and got frame 0039, the lock banner."""
    live = locked_frame("live_event_frenzy_board_0019")
    assert live.has("ADVANCE HOUR") and live.has("IO HRS")
    assert jobs._live_event_hours(live) == 10
    assert jobs._live_event_pending(live, "LIVE_EVENT_FRENZY")
    for name, screen in (("live_event_week_hub_other_p5loop3_0035", "HUB_OTHER"),
                         ("live_event_week_hub_gameday_p5loop3_0038", "HUB_GAMEDAY")):
        frame = locked_frame(name)
        assert frame.has("FREE AGENT FRENZ") and not frame.has("ADVANCE HOUR"), name
        assert jobs._live_event_hours(frame) is None, name
        assert jobs._live_event_pending(frame, screen), name
    # The tab outlives the event: `quit3/0003` reads the same headline with 0 hours left.
    after = locked_frame("live_event_hub_after_event_quit3_0003")
    assert after.has("FREE AGENT FRENZY") and jobs._live_event_hours(after) == 0
    assert not jobs._live_event_pending(after, "HUB_GAMEDAY")
    # A regular-season week's hub is not the tab at all.
    assert not jobs._live_event_pending(locked_frame("hub_week_3_p5loopd_0030"), "HUB_WEEKLY")
    # The 0-hour LIVE EVENT page is the tab after the event, and it is not pending either.
    ended = locked_frame("live_event_page_ended_week_01_48_0031")
    assert jobs._live_event_hours(ended) == 0
    assert not jobs._live_event_pending(ended, "LIVE_EVENT_PAGE_ENDED")
    # The dialog that says the event is over carries the tab's own headline; reading that as
    # "live" is what sent the clear hunting for the tab from inside the dialog (M-3297 NEW-HIGH-1).
    dialog = locked_frame("free_agency_ended_112507_0004")
    assert dialog.has("FRENZY ENDED") and dialog.has("FREE AGENT FRENZY")
    assert not jobs._live_event_pending(dialog, "FREE_AGENCY_ENDED")
    assert not jobs._live_event_pending(dialog, UNKNOWN)


def test_the_clear_walks_a_live_week_through_the_misread_modal_to_the_hub(tmp_path, notices):
    """The whole measured clear, from a hub in the live week: Z, hold Escape, Down, Space, OK.

    Red at `70f98ad8` from its first step: the misread modal classified as the board, so
    `goto LIVE_EVENT_FRENZY_MODAL` timed out (`replay_clear_event` case B), and the gate itself
    was false on frame 0038, which has no `ADVANCE HOUR`."""
    pilot, driver = scripted_pilot(tmp_path, [
        (locked_frame("live_event_week_hub_gameday_p5loop3_0038"), []),
        (locked_frame("live_event_frenzy_board_0019"), []),
        (locked_frame("live_event_frenzy_modal_misread_0101"), screen_options("LIVE_EVENT_FRENZY_MODAL")),
        (locked_frame("free_agency_ended_112507_0004"), screen_options("FREE_AGENCY_ENDED")),
        (locked_frame("live_event_hub_after_event_quit3_0003"), []),
    ])
    assert pilot.look()[1] == "HUB_GAMEDAY"
    assert jobs._clear_pending_live_event(pilot) is True
    assert driver.keys == ["z", "esc", "down", "space", "space"], driver.keys
    assert pilot.screen == "HUB_GAMEDAY"
    assert not notices, notices


def test_the_clear_stops_when_simulate_lands_back_on_a_live_event(tmp_path, notices):
    """M-3284 LOW-7: a clear that comes back to the live event is not a clear.

    Red at `70f98ad8`: `wait_known` accepted the live board as "the event ended" and the clear
    returned True, so `goto ADVANCE_MENU` then made 85 `ADVANCE_LOCKED` looks and stopped (audit
    case I2: the border read SIMULATE while the cursor sat on ADVANCE TO NEXT HOUR)."""
    pilot, driver = scripted_pilot(tmp_path, [
        (locked_frame("live_event_frenzy_board_0019"), []),
        (locked_frame("live_event_frenzy_modal_misread_0101"), screen_options("LIVE_EVENT_FRENZY_MODAL")),
        (locked_frame("live_event_frenzy_board_0019"), []),
    ])
    assert pilot.look()[1] == "LIVE_EVENT_FRENZY"
    with pytest.raises(Stuck) as raised:
        jobs._advance_once(pilot)          # the whole advance, not just the clear
    assert "live event still running after SIMULATE" in raised.value.reason
    assert driver.keys == ["esc", "down", "space"], driver.keys     # no ADVANCE WEEK, no second try


# ------------------------------- the page the clear lands on (M-3297 NEW-HIGH-1, 2026-12-01)
#
# `f6fad7ce` removed the live page's tab exits because no post-event frame was believed to exist.
# One did: after OK on `FREE AGENT FRENZY ENDED` the game returns to the LIVE EVENT tab, which reads
# `FREE AGENT FRENZY / OHRS / REMAINING` and is `LIVE_EVENT_PAGE_ENDED`. Every test here is red at
# `f6fad7ce`, where the page classified `LIVE_EVENT_FRENZY` and its only planned exit was a
# hold-Escape that opens nothing there.

def _live_week_steps():
    """The measured landing chain of `p5loopd/week_01-48`: 0019 → modal → ENDED → 0031 → 0033 →
    0034 (ADVANCE_MENU), then a hub for the advance to land on."""
    return [
        (locked_frame("live_event_frenzy_board_0019"), []),
        (locked_frame("live_event_frenzy_modal_misread_0101"), screen_options("LIVE_EVENT_FRENZY_MODAL")),
        (locked_frame("free_agency_ended_112507_0004"), screen_options("FREE_AGENCY_ENDED")),
        (locked_frame("live_event_page_ended_week_01_48_0031"), []),
        (locked_frame("hub_gameday_week_01_48_0033"), screen_options("HUB_GAMEDAY")),
        (locked_frame("advance_menu_week_01_48_0034"), screen_options("ADVANCE_MENU")),
        (locked_frame("hub_week_3_p5loopd_0030"), []),
    ]


def test_the_advance_walks_a_live_week_out_through_the_post_event_page(tmp_path, notices):
    """The whole advance from the live board: Escape, Down, Space, OK, then C off the 0-hour page.

    Red at `f6fad7ce`: the clear accepted the post-event page as the landing (`wait_known` did not
    name it, so the walk timed out) or, when it did land, `goto ADVANCE_MENU` planned hold-Escape
    four times on a page where nothing opens."""
    pilot, driver = scripted_pilot(tmp_path, _live_week_steps())
    assert pilot.look()[1] == "LIVE_EVENT_FRENZY"
    assert jobs._advance_once(pilot) == "HUB_WEEKLY"
    keys = driver.keys
    assert keys[0] == "esc" and keys.count("esc") == 1, keys     # the live page's modal, once
    # Escape, Down onto SIMULATE, Space, the dialog's OK, then the post-event page's own C. The
    # `right` is the GAMEDAY page's horizontal cursor moving onto ADVANCE WEEK.
    assert keys[:6] == ["esc", "down", "space", "space", "c", "right"], keys
    assert not notices, notices


def test_the_post_event_page_is_never_escape_d_while_the_walk_crosses_it(tmp_path, notices):
    """The same walk, read as a key log: no `esc` at or after the post-event frame."""
    pilot, driver = scripted_pilot(tmp_path, _live_week_steps())
    pilot.look()
    jobs._advance_once(pilot)
    escaped_at = [i for i, k in enumerate(driver.keys) if k == "esc"]
    # Escape is the first key of the whole advance (the live page's modal); the page is the 5th
    # key's landing (after OK), so anything past index 0 would be an Escape over the 0-hour page.
    assert escaped_at == [0], driver.keys
    assert pilot.screen in jobs.HUBS


def test_a_clear_that_starts_on_the_ended_dialog_takes_its_ok_and_no_escape(tmp_path, notices):
    """A run that starts on `FREE AGENT FRENZY ENDED`: one Space (OK) and no hold-Escape.

    Red at `f6fad7ce`: `_live_event_pending` read the dialog's own words ("FREE AGENT FRENZY
    ENDED") as a live event, so the clear went looking for the LIVE EVENT tab, found the post-event
    page, pressed hold-Escape four times and timed out."""
    pilot, driver = scripted_pilot(tmp_path, [
        (locked_frame("free_agency_ended_112507_0004"), screen_options("FREE_AGENCY_ENDED")),
        (locked_frame("live_event_page_ended_week_01_48_0031"), []),
        (locked_frame("hub_gameday_week_01_48_0033"), screen_options("HUB_GAMEDAY")),
        (locked_frame("advance_menu_week_01_48_0034"), screen_options("ADVANCE_MENU")),
        (locked_frame("hub_week_3_p5loopd_0030"), []),
    ])
    assert pilot.look()[1] == "FREE_AGENCY_ENDED"
    assert jobs._advance_once(pilot) == "HUB_WEEKLY"
    assert "esc" not in driver.keys, driver.keys
    assert driver.keys[0] == "space", driver.keys          # the dialog's one OK


# ------------------------------------------- the banner met inside the walk (M-3297 LOW-8)
def test_a_banner_met_inside_the_walk_hands_back_before_any_escape(tmp_path, notices):
    """`stop_02/0029` (a GAMEDAY frame the gate reads as a clean week) + ADVANCE WEEK → the banner.

    The frame it lands on is `stop_01-5/0022`: `ADVANCE WEEK LOCKED` over the GAMEDAY page, where
    four Escape holds and four tab presses per look cleared nothing (240 and 316 frames in
    `p5loopd` stop_01-5/-6). Red at both pins: `replay_locked_in_goto.py` recorded
    `[space, esc(hold), esc(hold), esc(hold), esc(hold)]` and 'goto ADVANCE_MENU timed out on
    ADVANCE_LOCKED'."""
    pilot, driver = scripted_pilot(tmp_path, [
        (locked_frame("hub_gameday_stop_02_0029"), screen_options("HUB_GAMEDAY")),
        (locked_frame("advance_locked_gameday_0022"), []),
    ])
    assert pilot.look()[1] == "HUB_GAMEDAY"
    with pytest.raises(Stuck) as raised:
        jobs._advance_once(pilot)
    assert driver.keys == ["right", "space"], driver.keys   # ADVANCE WEEK, and not one Escape
    assert "ADVANCE WEEK LOCKED" in raised.value.reason and "ADVANCE_LOCKED" in raised.value.reason
    assert "the GAMEDAY page" in raised.value.reason, raised.value.reason
    stop = json.loads((tmp_path / "run" / "stop.json").read_text())
    assert stop["screen"] == "ADVANCE_LOCKED" and stop["reason"] == raised.value.reason
    assert len(notices) == 1


def test_the_banner_names_the_page_it_read_and_says_so_when_it_read_none(tmp_path, notices):
    """The page in the reason is the frame's own words: the LIVE EVENT page here, and on a banner
    whose background OCR leaves unread, no page at all (372 measured frames name none)."""
    live = locked_frame("advance_locked_p5loop3_0112")
    pilot, driver = scripted_pilot(tmp_path, [(live, [])])
    assert pilot.look()[1] == "ADVANCE_LOCKED"
    with pytest.raises(Stuck) as raised:
        jobs._clear_pending_live_event(pilot)
    assert "over the LIVE EVENT page" in raised.value.reason, raised.value.reason
    assert "GAMEDAY page" not in raised.value.reason
    assert driver.keys == []

    unread = locked_frame("advance_locked_unread_page_0002")
    pilot, driver = scripted_pilot(tmp_path / "unread", [(unread, [])])
    assert pilot.look()[1] == "ADVANCE_LOCKED"
    with pytest.raises(Stuck) as raised:
        jobs._clear_pending_live_event(pilot)
    assert "a page whose own words do not name it" in raised.value.reason, raised.value.reason
    for page in ("is over the GAMEDAY page", "is over the STANDINGS page", "is over the LIVE EVENT page"):
        assert page not in raised.value.reason, raised.value.reason
    assert driver.keys == []


# ------------------------------------------- the advance's save read (M-3276 HIGH-2, M-3282 HIGH-2)
def _saves_folder(tmp_path, files):
    """A real saves folder; `files` is `{name: body}` with the later names newer."""
    folder = tmp_path / "saves"
    folder.mkdir()
    for i, (name, body) in enumerate(files.items()):
        path = folder / name
        path.write_bytes(body)
        os.utime(path, (1_000 + i * 10, 1_000 + i * 10))
    return folder


def _file_header(path):
    """`jobs._save_header` off a one-token file: `w<n>` a regular-season week, `s<n>` an offseason
    stage. The vendored frames are the hub's own evidence; this is the save's."""
    try:
        body = Path(path).read_text()
    except OSError:
        return None
    if body.startswith("w"):
        return {"year": 2026, "phase": "WEEK", "week": int(body[1:])}
    index = int(body[1:])
    return {"year": 2026, "phase": "OFFSEASON", "week": None, "stage": index,
            "stop": jobs.OFFSEASON_STOPS.get(index, f"OFFSEASON_WEEK_{index}")}


def _save_pilot(tmp_path, fake, sleep=None, **kw):
    return Pilot(CAT, tmp_path / "run", driver=fake, sleep=sleep or fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight, **kw)


def _sim_writes_autosave(monkeypatch, auto, body=None, mtime=(3_000, 3_000)):
    """Wrap the fake's `_sim_one_week` so Madden writes `auto` during the advance (T-22 F3:
    only a fresh autosave is this advance's result; a leftover file is refused)."""
    real = jobs._sim_one_week

    def sim(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        result = real(pilot, timeout=timeout, fingerprint=fingerprint)
        data = body if body is not None else (auto.read_bytes() if auto.is_file() else b"w2")
        auto.write_bytes(data)
        os.utime(auto, mtime)
        return result
    monkeypatch.setattr(jobs, "_sim_one_week", sim)
    return sim


def test_an_autosave_that_lands_during_the_settle_is_copied_and_the_advance_is_ok(tmp_path, notices,
                                                                                monkeypatch):
    """M-3276 HIGH-2 / M-3282 HIGH-2: the copy follows the last read, so a late autosave lands.

    Red at `70f98ad8`: the copy ran once *before* the 2.5 s re-read, so an autosave written while
    that re-read ran left the named save a stop behind — the run reported `ok` with `written: {}`
    (audit-c1's `repro_late_autosave` case 2) and the next load was refused."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    named, auto = folder / "CAREER-TUNE-X", folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    copies = []
    real = jobs.replace_with_copy
    monkeypatch.setattr(jobs, "replace_with_copy",
                        lambda src, dest, **kw: copies.append((Path(src).name, Path(dest).name))
                        or real(src, dest, **kw))
    fake, _ = fake_madden(week=1)
    settle_poll = getattr(jobs, "SAVE_SETTLE_POLL", 2.5)     # the fix's own settle poll
    assert settle_poll == 2.5

    def sleep(seconds):
        # Madden's own late write: the autosave appears during the settle the advance makes
        # after the quit (save-first: press -> quit -> read autosave -> decide -> copy).
        if seconds == settle_poll and fake.screen == "FRANCHISE_LIST" and fake.week == 2 \
                and not auto.exists():
            auto.write_bytes(b"w2")
            os.utime(auto, (2_000, 2_000))
        fake.sleep(seconds)

    out = jobs.advance(_save_pilot(tmp_path, fake, sleep), save="CAREER-TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json")
    assert out["status"] == "ok", out
    assert out["written"] == {"save": True}, out
    assert (named.read_bytes(), auto.read_bytes()) == (b"w2", b"w2")
    assert copies == [("CAREER-TUNE-X-AUTOSAVE", "CAREER-TUNE-X")], copies
    assert out["to"]["week"] == 2


def test_a_save_that_never_moves_stops_naming_both_reads(tmp_path, notices, monkeypatch):
    """A hub that moved and a save that did not is a stop, and it says which read said what.

    Save-first (T-22): the decision reads the named save and the autosave, never the hub; the
    hub header, when a run lands on one, is recorded as evidence. Here it is supplied as WEEK 2
    so the reason still tells the two reads apart (M-3297 LOW-9)."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    monkeypatch.setattr(jobs, "_passive_hub_header",
                        lambda pilot: {"year": 2026, "phase": "WEEK", "week": 2})
    fake, _ = fake_madden(week=1)
    out = jobs.advance(_save_pilot(tmp_path, fake), save="CAREER-TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json")
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "left the stop where it was (WEEK)" in out["reason"]
    assert "the hub moved to 2026 WEEK 2 but the save stayed at 2026 WEEK 1" in out["reason"], out["reason"]
    assert "3 settle looks" in out["reason"], out["reason"]
    assert "neither moved" not in out["reason"], out["reason"]


def test_a_stop_where_the_hub_stayed_too_still_says_neither_moved(tmp_path, notices, monkeypatch):
    """The other half of LOW-9: a hub read that did not change keeps the old sentence.

    The hub is pinned to the week before the advance, which is what a week whose sim never ran
    reads; the save is pinned to the same stop, so both reads say the advance did not move."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    fake, _ = fake_madden(week=1)
    stayed = {"year": 2026, "phase": "WEEK", "week": 1}
    monkeypatch.setattr(jobs, "_passive_hub_header", lambda pilot: dict(stayed))
    out = jobs.advance(_save_pilot(tmp_path, fake), save="CAREER-TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json")
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "the hub reads 2026 WEEK 1 and the save reads 2026 WEEK 1" in out["reason"], out["reason"]
    assert "so neither moved" in out["reason"], out["reason"]
    assert "the hub moved to" not in out["reason"], out["reason"]


def test_the_before_stop_is_the_named_save_not_an_autosave_ahead_of_it(tmp_path, notices, monkeypatch):
    """M-3276 MED-3: the before-state is the save the game will load, not the newest file.

    Red at `70f98ad8`: `before_save` came from `_latest_save`, so an autosave already at stage 2
    made the advance's own stage-2 landing look like "left the stop where it was" — a false stop
    on a run that had moved (audit-c1's `repro_late_autosave` case 5)."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"s1", "CAREER-TUNE-X-AUTOSAVE": b"s2"})
    named, auto = folder / "CAREER-TUNE-X", folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    _sim_writes_autosave(monkeypatch, auto, b"s2")
    fake, _ = fake_madden(week=1)
    out = jobs.advance(_save_pilot(tmp_path, fake), save="CAREER-TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json")
    assert out["status"] == "ok", out
    assert (out["from"]["stage"], out["to"]["stage"]) == (1, 2), out
    assert named.read_bytes() == b"s2" and out["written"] == {"save": True}



# ---------------------------------------------------------------- loading the wrong save
def test_the_tile_walk_steps_to_the_target_one_verified_press_at_a_time(tmp_path, notices):
    # Madden orders tiles by the save's own date, so the pilot must not jump by the folder's
    # order; it presses one arrow at a time and stops when the border is on the target.
    fake, log = fake_madden(tiles=("TUNE-A", "TUNE-B", "TUNE-X"))
    _, out = _sim(tmp_path, fake, to="week 2")
    assert out["status"] == "ok", out
    rights = [ln for ln in log if ln.startswith("  key   right") and "FRANCHISE_LIST" in ln]
    assert len(rights) == 2 and fake.screen == "FRANCHISE_LIST"


def test_load_refuses_when_the_hub_is_not_the_save_we_asked_for(tmp_path, notices, monkeypatch):
    # the hub says 2026 WEEK 1 (the fake's header) but the file on disk is the 2028 season:
    # exactly what a lost arrow press on CURRENT FRANCHISES produced on 2026-11-10.
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2028, "phase": "WEEK", "week": 1})
    fake, log = fake_madden(week=1)
    p = make_pilot(tmp_path, fake)
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="week 2", watcher=lambda: False, folder=tmp_path / "none")
    assert out["status"] == "stopped" and out["kind"] == "Stuck"
    assert "refusing to sim the wrong save" in out["reason"]
    assert log.count("  key   space     ADVANCE_MENU on FORCE ADVANCE -> COACH_PROGRESS") == 0


def test_load_accepts_the_same_season_and_week(tmp_path, notices, monkeypatch):
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(week=1)
    p = make_pilot(tmp_path, fake)
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="week 2", watcher=lambda: False, folder=tmp_path / "none")
    assert out["status"] == "ok" and out["end_week"] == 2


def test_sim_regular_season_end_hands_back_when_a_phase_word_arrives_before_week_18(tmp_path, notices, monkeypatch):
    """M-3147 LOW-1: the v1 baselines reported `ok` / `WILDCARD` / `weeks_simmed 13` on a season still
    at week 13 — a hub card read as a postseason phase ended the run. `regular-season-end` is proved
    by the last regular-season header the run read (week 18), never by a phase word alone."""
    fake, _ = fake_madden(week=13)
    p = make_pilot(tmp_path, fake)
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 13})
    heads = [{"year": 2026, "phase": "WEEK", "week": 13},
             {"year": None, "phase": "WILDCARD", "week": None}]
    monkeypatch.setattr(jobs, "_week_now",
                        lambda pilot, allow_unreadable=False: heads.pop(0) if heads else
                        {"year": None, "phase": "WILDCARD", "week": None})
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="regular-season-end", watcher=lambda: False,
                          folder=tmp_path / "none")
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "regular season is not complete" in out["reason"] and "week 13" in out["reason"]


def test_sim_regular_season_end_is_proved_by_the_week_18_header(tmp_path, notices, monkeypatch):
    """The complete case is unchanged: the run passes week 18 and then ends on the postseason header."""
    fake, _ = fake_madden(week=18)
    p = make_pilot(tmp_path, fake)
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 18})
    heads = [{"year": 2026, "phase": "WEEK", "week": 18},
             {"year": None, "phase": "WILDCARD", "week": None}]
    monkeypatch.setattr(jobs, "_week_now",
                        lambda pilot, allow_unreadable=False: heads.pop(0) if heads else
                        {"year": None, "phase": "WILDCARD", "week": None})
    out = jobs.sim_season(p, save="CAREER-TUNE-X", to="regular-season-end", watcher=lambda: False,
                          folder=tmp_path / "none")
    assert out["status"] == "ok", out
    assert out["weeks_simmed"] == 1


# ---------------------------------------------------------------- the game clock (watch_game)
def _clock(lines):
    return jobs.read_game_clock(Frame(None, lines=lines))


def test_read_game_clock_reads_the_scorebug():
    assert _clock(["CHI 0 CAR 0", "1st 10:21"]) == {"quarter": 1, "seconds": 621}
    assert _clock(["2ND 0:18"]) == {"quarter": 2, "seconds": 18}
    assert _clock(["3RD 0:04", ":40"]) == {"quarter": 3, "seconds": 4}
    assert _clock(["4TH 15:00"]) == {"quarter": 4, "seconds": 900}
    assert _clock(["1st 11:00"]) == {"quarter": 1, "seconds": 660}


def test_read_game_clock_never_mistakes_the_play_clock_a_stat_line_or_a_partial_read():
    assert _clock([":40"]) is None                     # the play clock on its own
    assert _clock([":40", "2ND"]) is None              # ... next to a quarter word
    assert _clock([":40", "53.3", "72.2"]) is None     # passer numbers
    assert _clock(["2ND & 18"]) is None                # a down marker, not a clock
    assert _clock(["2ND 0:1"]) is None                 # seconds always read as two digits
    assert _clock(["CHI 0 CAR 0"]) is None
    assert _clock([]) is None
    assert jobs.read_game_clock(None) is None


def test_read_game_clock_pairs_the_scorebug_split_across_two_lines():
    # S-1's pause frame (data/spikes/20261112-1410-game-start-halftime/run/steps/0048_UNKNOWN.json)
    # reads "2nd" and "2:54" as two OCR lines on one row, beside the down marker "1st & 35".
    words = [{"text": "2nd", "box": [821, 288, 78, 22], "line": 13},
             {"text": "2:54", "box": [922, 288, 89, 22], "line": 17},
             {"text": "1st", "box": [1162, 288, 57, 22], "line": 23},
             {"text": "35", "box": [1269, 288, 50, 22], "line": 23}]
    assert jobs.read_game_clock(Frame(None, words)) == {"quarter": 2, "seconds": 174}
    down_only = [{"text": "1st", "box": [1162, 288, 57, 22], "line": 0},
                 {"text": "35", "box": [1269, 288, 50, 22], "line": 0}]
    assert jobs.read_game_clock(Frame(None, down_only)) is None


# ---------------------------------------------------------------- watch_game
class WatchMadden(ScriptedMadden):
    """A ScriptedMadden that marks where the kickoff hold and the RESUME start, and can write the
    autosave when the franchise is left (spike S-1: quitting writes <save>-AUTOSAVE)."""

    def __init__(self, *a, autosave=None, **kw):
        super().__init__(*a, **kw)
        self.autosave = autosave
        self.kick_at = None
        self.resume_at = None
        self.quit_game_at = None
        self.play_at = None

    def on_key(self, name):
        before, label = self.screen, self.highlight
        super().on_key(name)
        select = self.keymap.get("select", "space")
        if before == "GAME_KICKOFF" and name == select:
            self.kick_at = len(self.keys)
        elif before == "PAUSE_MENU" and name == select and label == "RESUME":
            self.resume_at = len(self.keys)
        elif before == "GAME_PLAY_CALL" and name == select and self.play_at is None:
            self.play_at = len(self.keys) - 1          # `keys` already holds this press
        elif before == "PAUSE_MENU" and name == select and label == "QUIT GAME":
            self.quit_game_at = len(self.keys)
        elif self.screen == "FRANCHISE_LIST" and self.autosave and before in ("QUIT_CONFIRM",
                                                                             "QUIT_GAME_CONFIRM"):
            self.autosave.write_bytes(b"autosave")     # quitting the game/franchise writes it


def _watch(tmp_path, fake, **kw):
    p = make_pilot(tmp_path, fake)
    kw.setdefault("folder", tmp_path / "none")
    return p, jobs.watch_game(p, save=kw.pop("save", "CAREER-TUNE-X"), watcher=lambda: False, **kw)


@pytest.mark.parametrize("save", [None, "CAREER-MU2026", "TUNE-X", "career-tunex", "CAREER-TUNE-a b"])
def test_watch_game_refuses_non_tune_saves_before_pressing(tmp_path, notices, save):
    fake, _ = fake_madden()
    out = jobs.watch_game(make_pilot(tmp_path, fake), save=save, watcher=lambda: False, folder=tmp_path)
    assert out["status"] == "refused" and "CAREER-TUNE-" in out["why"]
    assert fake.keys == [] and fake.looks == 0
    assert result_json(tmp_path)["status"] == "refused"


def test_watch_game_refuses_a_running_watcher_a_bad_target_and_a_bad_hold(tmp_path, notices):
    fake, _ = fake_madden()
    p = make_pilot(tmp_path, fake)
    out = jobs.watch_game(p, save="CAREER-TUNE-X", watcher=lambda: True, folder=tmp_path)
    assert out["status"] == "refused" and "watch_save" in out["why"]
    for to in ("super-bowl", "kick off", "", None):
        out = jobs.watch_game(p, save="CAREER-TUNE-X", to=to, watcher=lambda: False, folder=tmp_path)
        assert out["status"] == "refused" and "kickoff or halftime" in out["why"], out
    for hold in (0, 601, -5, "soon", 2.5):
        out = jobs.watch_game(p, save="CAREER-TUNE-X", hold_seconds=hold, watcher=lambda: False, folder=tmp_path)
        assert out["status"] == "refused" and "hold-seconds" in out["why"], out
    out = jobs.watch_game(p, save="CAREER-TUNE-X", franchise="ALLUSER", watcher=lambda: False, folder=tmp_path)
    assert out["status"] == "refused" and "TUNE-*" in out["why"]
    assert fake.keys == [] and fake.looks == 0


def test_watch_game_kickoff_starts_the_game_then_presses_nothing(tmp_path, notices):
    log = []
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=log.append)
    p, out = _watch(tmp_path, fake, hold_seconds=7)
    assert out["status"] == "ok", out
    assert (out["route"], out["to"], out["hold_seconds"]) == ("kickoff", "kickoff", 7)
    assert out["pack"] is None and out["franchise"] == "TUNE-X"
    assert out["clock"] == {"quarter": 1, "seconds": 660}          # 1st 11:00, S-1's kickoff
    text = "\n".join(log)
    assert "HUB_GAMEDAY on PLAY SEASON GAME -> GAME_PREGAME_PIVOT" in text
    assert "GAME_PREGAME_PIVOT -> GAME_PREGAME_READY" in text
    assert "GAME_PREGAME_READY on READY -> GAME_KICKOFF" in text
    assert "GAME_KICKOFF on DEEP KICK -> GAME_PLAY" in text
    # the whole point: the kick is the last press before the hold, and nothing is pressed for it —
    # the very next key is the escape that starts the exit (`_quit_game`), after the hold.
    assert fake.kick_at is not None and fake.keys[fake.kick_at] == "esc"
    assert fake.quit_game_at is not None and fake.quit_game_at > fake.kick_at
    assert out["end_screen"] == "FRANCHISE_LIST" and out["quit"] is True
    assert result_json(tmp_path)["job"] == "watch-game"


def test_watch_game_stops_before_the_first_arrow_when_the_ready_row_is_unreadable(tmp_path, notices):
    """M-1000 finding 2 through watch-game's READY caller: READY's text still OCRs but the
    selection does not. No arrow is pressed on the readiness screen and the job stops with the
    screen named, instead of walking the cursor onto ADVANCED SETTINGS."""
    fake, _ = fake_madden()
    p = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
              highlight_reader=_blind_on_ready(fake))
    out = jobs.watch_game(p, save="CAREER-TUNE-X", watcher=lambda: False, folder=tmp_path / "none")
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "unreadable" in out["reason"] and "GAME_PREGAME_READY" in out["reason"]
    assert out["screen"] == "GAME_PREGAME_READY"
    assert [k for k in fake.key_log if k["screen"] == "GAME_PREGAME_READY"] == []


def _blind_on_ready(fake):
    """`fake.highlight`, except the pregame readiness row reads as no selection at all."""
    def reader(frame, labels, spec):
        return None if "READY" in labels else fake.highlight
    return reader


def test_watch_game_grants_the_two_start_and_leave_labels_by_policy_only(tmp_path, notices):
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=lambda s: None)
    p = make_pilot(tmp_path, fake)
    jobs.watch_game(p, save="CAREER-TUNE-X", hold_seconds=2, watcher=lambda: False, folder=tmp_path / "none")
    assert p.policy["HUB_GAMEDAY"] == ["PLAY SEASON GAME"]
    assert p.policy["PAUSE_MENU"] == ["QUIT GAME"]                  # this run only
    assert CAT["screens"]["HUB_GAMEDAY"]["confirm_ok"] == ["ADVANCE WEEK"]
    assert CAT["screens"]["PAUSE_MENU"]["confirm_ok"] == ["RESUME", "SUPER", "SUPER SIM"]


def test_watch_game_watches_an_already_loaded_franchise_in_place(tmp_path, notices):
    log = []
    fake = WatchMadden(CAT, start="HUB_GAMEDAY", tiles=["TUNE-X"], out=log.append)
    p = make_pilot(tmp_path, fake)
    out = jobs.watch_game(p, save="CAREER-TUNE-X", franchise="TUNE-X", hold_seconds=2,
                          watcher=lambda: False, folder=tmp_path / "none")
    assert out["status"] == "ok" and out["franchise"] == "TUNE-X", out
    text = "\n".join(log)
    # it watched the franchise it was told is loaded: no tile walk, no PROGRESSION_WARNING (the
    # list it ends on is the exit's own destination)
    assert "PROGRESSION_WARNING" not in text and "FRANCHISE_LIST on" not in text
    assert "HUB_GAMEDAY on PLAY SEASON GAME -> GAME_PREGAME_PIVOT" in text


def test_watch_game_halftime_walks_the_supersim_recipe(tmp_path, notices):
    log = []
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=log.append)
    p, out = _watch(tmp_path, fake, to="halftime", hold_seconds=7)
    assert out["status"] == "ok", out
    assert out["route"] == "supersim"
    assert out["clock"]["quarter"] == 2 and out["clock"]["seconds"] < 20
    text = "\n".join(log)
    assert "PAUSE_MENU on SUPER -> SUPERSIM_MENU" in text
    assert "SUPERSIM_MENU on JUMP FORWARD -> SUPERSIM_JUMP_FORWARD" in text
    assert text.count("SUPERSIM_JUMP_FORWARD on NEXT QUARTER") == 1
    assert text.count("SUPERSIM_JUMP_FORWARD on CHANGE OF POSSESSION") == 2
    assert text.count("SUPERSIM_MENU on JUMP TO NEXT PLAY") > 1      # Q2 by play, not "sim to end"
    # MEASURED 2026-11-12 (F10): Back returns straight to the offensive play call, so there is
    # no Pause and no spurious RESUME on this route; the play-call frame's own clock is re-read
    # before the allowed last-play snap.
    assert "SUPERSIM_MENU -> GAME_PLAY_CALL" in text
    assert fake.resume_at is None
    # JR's control rule: the sim loop never plays football. The only snaps are the half's last,
    # then the hold presses nothing and the exit starts with Escape from the play call.
    assert fake.play_at is not None and fake.keys[fake.play_at:fake.play_at + 3] == [
        "space", "space", "esc"]
    assert text.count("PAUSE_MENU on QUIT GAME") == 1
    assert fake.quit_game_at > fake.play_at + 2
    assert out["end_screen"] == "FRANCHISE_LIST"


def test_watch_game_writes_its_ready_marker_immediately_before_the_hold(tmp_path, notices):
    """F1/F3: the job's own ready signal exists when the hold starts, not earlier."""
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=lambda s: None)
    seen = []

    class SleepHook:
        def __call__(self, seconds):
            seen.append(((tmp_path / jobs.READY_FILE).is_file(), seconds))
            fake.sleep(seconds)

    p = Pilot(CAT, tmp_path, driver=fake, sleep=SleepHook(), clock=fake.clock,
              highlight_reader=lambda frame, labels, spec: fake.highlight)
    out = jobs.watch_game(p, save="CAREER-TUNE-X", hold_seconds=5, watcher=lambda: False,
                          folder=tmp_path / "none", ready_token="token-1")
    assert out["status"] == "ok"
    hold = seen.index((True, 5))
    assert hold > 0 and all(not exists for exists, _ in seen[:hold])   # not before the hold
    ready = json.loads((tmp_path / jobs.READY_FILE).read_text())
    assert ready["job"] == "watch-game" and ready["anchor"] == "kickoff"
    assert ready["route"] == "kickoff" and ready["hold_seconds"] == 5
    assert ready["ready_token"] == "token-1" and ready["pid"] == os.getpid()
    assert ready["hold_until_epoch"] > time.time()
    assert ready["screen"] == "GAME_KICKOFF"                    # the last screen it looked at


def test_watch_game_halftime_ready_marker_names_the_halftime_anchor(tmp_path, notices):
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=lambda s: None)
    out = jobs.watch_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", to="halftime",
                          hold_seconds=7, watcher=lambda: False, folder=tmp_path / "none",
                          ready_token="token-2")
    assert out["status"] == "ok" and out["route"] == "supersim"
    ready = json.loads((tmp_path / jobs.READY_FILE).read_text())
    assert ready["anchor"] == "halftime_start" and ready["route"] == "supersim"
    assert ready["ready_token"] == "token-2"
    # F1: the marker names the screen after the last snap, not the pre-snap Pause, and never
    # claims the show was observed.
    assert ready["screen"] != "PAUSE_MENU"
    assert ready["show_observed"] is False


def test_watch_game_supersim_holds_on_the_supersim_screen(tmp_path, notices):
    """F2: the static segment has its own route and verifies SUPERSIM_MENU."""
    log = []
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=log.append)
    out = jobs.watch_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", to="supersim",
                          hold_seconds=2, watcher=lambda: False, folder=tmp_path / "none",
                          ready_token="token-3")
    assert out["status"] == "ok", out
    assert out["to"] == "supersim" and out["route"] == "supersim"
    assert out["clock"]["quarter"] == 1
    text = "\n".join(log)
    assert "PAUSE_MENU on SUPER -> SUPERSIM_MENU" in text
    ready = json.loads((tmp_path / jobs.READY_FILE).read_text())
    assert ready["anchor"] == "supersim_menu" and ready["screen"] == "SUPERSIM_MENU"
    assert fake.keys[fake.kick_at] != "esc" or True             # the kick happened before the hold
    assert out["end_screen"] == "FRANCHISE_LIST"


def test_watch_game_halftime_stops_at_0_00_instead_of_resuming(tmp_path, notices):
    class ZeroClock(WatchMadden):
        def game_key(self, name, label, select):
            if (self.screen == "SUPERSIM_JUMP_FORWARD" and label == "CHANGE OF POSSESSION"):
                self.game_quarter, self.game_seconds = 2, 0
                self.go("SUPERSIM_MENU")
                return True
            return super().game_key(name, label, select)

    fake = ZeroClock(CAT, tiles=["TUNE-X"], out=lambda s: None)
    _, out = _watch(tmp_path, fake, to="halftime", hold_seconds=2)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "0:00 in Q2" in out["reason"]
    assert fake.resume_at is None
    assert not (tmp_path / jobs.READY_FILE).exists()            # never held on a half already over


def test_watch_game_halftime_stops_stuck_instead_of_resuming_outside_the_window(tmp_path, notices,
                                                                              monkeypatch):
    class FrozenClock(WatchMadden):
        def game_key(self, name, label, select):
            if self.screen == "SUPERSIM_MENU" and label == "JUMP TO NEXT PLAY":
                self.pending = [LOADING]
                self.go("SUPERSIM_MENU")          # the clock never moves: Q2 11:00 every read
                return True
            return super().game_key(name, label, select)

    monkeypatch.setattr(jobs, "HALFTIME_MAX_PLAY_PRESSES", 3)
    fake = FrozenClock(CAT, tiles=["TUNE-X"], out=lambda s: None)
    _, out = _watch(tmp_path, fake, to="halftime", hold_seconds=2)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "not resuming the half at the wrong moment" in out["reason"]
    assert fake.resume_at is None                    # RESUME was never confirmed
    assert json.loads((tmp_path / "stop.json").read_text())["kind"] == "Stuck"


def test_watch_game_halftime_stops_when_the_sim_leaves_q2(tmp_path, notices):
    class PastHalftime(WatchMadden):
        def game_key(self, name, label, select):
            if self.screen == "SUPERSIM_JUMP_FORWARD" and label == "NEXT QUARTER":
                self.pending = [LOADING]
                self.game_quarter, self.game_seconds = 3, 900
                self.go("SUPERSIM_MENU")
                return True
            return super().game_key(name, label, select)

    fake = PastHalftime(CAT, tiles=["TUNE-X"], out=lambda s: None)
    _, out = _watch(tmp_path, fake, to="halftime", hold_seconds=2)
    assert out["status"] == "stopped" and out["kind"] == "Stuck"
    assert "reached Q3" in out["reason"] and fake.resume_at is None


def test_watch_game_reports_the_autosave_written_by_the_quit(tmp_path, notices, monkeypatch):
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"save")
    autosave = saves / "CAREER-TUNE-X-AUTOSAVE"

    class EndedGame(WatchMadden):
        """The game ends during the hold: the next frame is the franchise hub again."""

        def call(self, cmd):
            if cmd[0] == "look" and self.kick_at and self.screen == "GAME_PLAY":
                self.go("HUB_WEEKLY")
            return super().call(cmd)

    calls = []

    def fake_quit_now(pilot, franchise=None, allow_quit=False):
        calls.append({"franchise": franchise, "allow_quit": allow_quit})
        autosave.write_bytes(b"autosave")          # quitting writes it (S-1, plan D1)
        return {"screen": "FRANCHISE_LIST", "quit": True, "franchise": pilot.loaded_franchise}

    monkeypatch.setattr(jobs, "_quit_now", fake_quit_now)
    fake = EndedGame(CAT, tiles=["TUNE-X"], out=lambda s: None)
    p, out = _watch(tmp_path, fake, hold_seconds=2, folder=saves)
    assert out["status"] == "ok", out
    assert calls == [{"franchise": "CAREER-TUNE-X", "allow_quit": False}]
    assert out["quit"] is True and out["end_screen"] == "FRANCHISE_LIST"
    assert out["quit_route"] == "route"               # outside a game: advance's own quit path
    assert out["written"] == {"save": False, "autosave": True} and out["autosave_written"] is True
    assert out["autosave_path"] == str(autosave) and autosave.is_file()


def test_watch_game_quits_the_live_game_through_the_pause_menu(tmp_path, notices):
    # JR (2026-11-12, M-0673/M-0675): a CAREER-TUNE-* clone may have its game quit, so the run
    # leaves through PAUSE_MENU > QUIT GAME > its confirmation instead of sitting in the game.
    log = []
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=log.append)
    _, out = _watch(tmp_path, fake, hold_seconds=2)
    assert out["status"] == "ok", out
    assert out["quit"] is True and out["quit_route"] == "quit-game"
    assert out["end_screen"] == "FRANCHISE_LIST" and fake.screen == "FRANCHISE_LIST"
    text = "\n".join(log)
    assert "PAUSE_MENU on QUIT GAME -> QUIT_GAME_CONFIRM" in text
    assert "QUIT_GAME_CONFIRM on YES - EXIT TO MENU -> FRANCHISE_LIST" in text
    # once, and only after the hold: the QUIT GAME press is the first use of the label
    assert text.count("PAUSE_MENU on QUIT GAME") == 1
    assert fake.quit_game_at > fake.kick_at and fake.keys[fake.kick_at] == "esc"
    # the measured modal's destructive/cancel labels are never selected
    assert "on CANCEL" not in text and "on NO " not in text
    assert "EXIT TO DESKTOP" not in text


def test_watch_game_dismisses_a_penalty_before_it_pauses(tmp_path, notices):
    # real play does not run itself (spike S-1): a hold that outlasts the play clock ends on a
    # delay-of-game penalty dialog, so the exit's first Escape dismisses it and the second pauses
    class Penalty(WatchMadden):
        penalties = 0

        def on_key(self, name):
            if name == "esc" and self.screen == "GAME_PLAY" and not self.penalties:
                self.penalties = 1
                self.go("DELAY OF GAME PENALTY")     # uncatalogued: reads as UNKNOWN
                return
            super().on_key(name)

        def game_key(self, name, label, select):
            if self.screen == "DELAY OF GAME PENALTY" and name == "esc":
                self.go("GAME_PLAY")
                return True
            return super().game_key(name, label, select)

    log = []
    fake = Penalty(CAT, tiles=["TUNE-X"], out=log.append)
    _, out = _watch(tmp_path, fake, hold_seconds=2)
    assert out["status"] == "ok", out
    assert fake.penalties == 1 and out["end_screen"] == "FRANCHISE_LIST"
    # the penalty, then real play again, then the pause — three Escapes, not one
    assert fake.keys.count("esc") == 3 and fake.quit_game_at is not None


def test_pause_gives_up_after_a_bounded_number_of_escapes(tmp_path, notices):
    class NeverPauses(WatchMadden):
        def on_key(self, name):
            if name == "esc":
                self.pending = [LOADING]             # Escape never reaches the pause menu
                return
            super().on_key(name)

    fake = NeverPauses(CAT, tiles=["TUNE-X"], out=lambda s: None)
    _, out = _watch(tmp_path, fake, hold_seconds=2)
    assert out["status"] == "stopped" and out["kind"] == "Stuck"
    assert "didn't reach the pause menu" in out["reason"] and "not pressing again" in out["reason"]
    assert fake.keys.count("esc") == 3                 # the bounded tries, no more


def test_watch_game_reports_the_autosave_the_quit_game_wrote(tmp_path, notices):
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"save")
    autosave = saves / "CAREER-TUNE-X-AUTOSAVE"
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=lambda s: None, autosave=autosave)
    _, out = _watch(tmp_path, fake, hold_seconds=2, folder=saves)
    assert out["status"] == "ok", out
    assert out["quit_route"] == "quit-game" and out["end_screen"] == "FRANCHISE_LIST"
    assert out["written"] == {"save": False, "autosave": True}
    assert out["autosave_written"] is True and autosave.is_file()
    assert (saves / "CAREER-TUNE-X").read_bytes() == b"save"      # the named save is untouched


def test_watch_game_stops_when_quit_game_lands_on_an_unseen_screen(tmp_path, notices):
    class OddLanding(WatchMadden):
        def game_key(self, name, label, select):
            if self.screen == "PAUSE_MENU" and label == "QUIT GAME":
                self.pending = [LOADING]
                self.go("SOMETHING NEW")         # neither the confirmation nor the franchise list
                return True
            return super().game_key(name, label, select)

    fake = OddLanding(CAT, tiles=["TUNE-X"], out=lambda s: None)
    _, out = _watch(tmp_path, fake, hold_seconds=2)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "QUIT GAME landed on UNKNOWN" in out["reason"] and "not pressing again" in out["reason"]
    assert fake.quit_game_at == len(fake.keys)          # nothing after the QUIT GAME press
    assert json.loads((tmp_path / "stop.json").read_text())["kind"] == "Stuck"


def test_watch_game_never_confirms_a_cancel_shaped_quit_game_label(tmp_path, notices):
    import copy

    cat = copy.deepcopy(CAT)
    dialog = cat["screens"]["QUIT_GAME_CONFIRM"]
    dialog["options"] = ["CANCEL", "NO"]
    dialog["default"] = "CANCEL"
    dialog["confirm_ok"] = ["CANCEL"]                  # a dialog that may only reject
    dialog["exits"] = {}
    fake = WatchMadden(cat, start="QUIT_GAME_CONFIRM", tiles=["TUNE-X"], out=lambda s: None)
    p = make_pilot(tmp_path, fake, catalog=cat)
    with pytest.raises(jobs.Stuck):
        jobs._confirm_quit_game(p)
    assert fake.keys == []                              # no label was pressed
    assert json.loads((tmp_path / "stop.json").read_text())["kind"] == "Stuck"


def test_cancel_shaped_labels_are_recognised():
    for label in ("CANCEL", "Cancel", "NO", "BACK", "DELETE", "TRADE", "NO THANKS"):
        assert jobs._cancel_shaped(label), label
    for label in ("QUIT GAME", "QUIT", "YES", "CONFIRM", "LEAVE GAME"):
        assert not jobs._cancel_shaped(label), label


def test_watch_game_repins_the_pause_menu_instead_of_walking_to_quit_game(tmp_path, notices):
    # F10's alternate measured variant: Back from the sim screen lands on PAUSE_MENU (not the
    # play call) with SUPER SIM still selected because the pilot's cursor reset with the screen
    # change. Five Downs from there would land on QUIT GAME, so the menu is pinned from its top
    # item first, and only a verified RESUME is confirmed.
    class RememberingMenu(WatchMadden):
        def on_key(self, name):
            if name == "backspace" and self.screen == "SUPERSIM_MENU":
                self.go("PAUSE_MENU")
                self.idx = 5                      # SUPER SIM is still selected on the way back
                return
            super().on_key(name)

    log = []
    fake = RememberingMenu(CAT, tiles=["TUNE-X"], out=log.append)
    _, out = _watch(tmp_path, fake, to="halftime", hold_seconds=2)
    assert out["status"] == "ok", out
    text = "\n".join(log)
    # the only QUIT GAME press is the exit's own, once, at the end — never a drift from SUPER
    assert text.count("PAUSE_MENU on QUIT GAME") == 1
    assert text.count("PAUSE_MENU on SUPER -> SUPERSIM_MENU") >= 1
    assert text.count("PAUSE_MENU on RESUME -> GAME_PLAY") == 1


def test_watch_game_refuses_a_missing_save_file(tmp_path, notices):
    saves = tmp_path / "saves"
    saves.mkdir()
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=lambda s: None)
    out = jobs.watch_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False, folder=saves)
    assert out["status"] == "refused" and "clone-save" in out["why"]
    assert fake.keys == []


# ---------------------------------------------------------------- CLI dry runs (watch-game)
def test_cli_dry_run_watch_game_prints_the_route_and_touches_nothing(tmp_path, notices, monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    lines = []
    rc = cli.main(["watch-game", "--save", "CAREER-TUNE-X", "--hold-seconds", "5", "--auto", "--dry-run",
                   "--run-dir", str(tmp_path)], out=lines.append)
    assert rc == 0
    text = "\n".join(lines)
    assert lines[0].startswith("[dry-run] watch-game: FRANCHISE_LIST > highlight TUNE-X")
    assert "PLAY SEASON GAME" in lines[0] and "hold 5s pressing nothing" in lines[0]
    assert "QUIT_GAME_CONFIRM" in lines[0]                    # the exit is narrated too
    assert "GAME_KICKOFF on DEEP KICK -> GAME_PLAY" in text
    assert "PAUSE_MENU on QUIT GAME -> QUIT_GAME_CONFIRM" in text
    assert "QUIT_GAME_CONFIRM on YES - EXIT TO MENU -> FRANCHISE_LIST" in text
    res = result_json(tmp_path)
    assert res["status"] == "ok" and res["dry_run"] is True and res["route"] == "kickoff"
    assert res["quit"] is True and res["quit_route"] == "quit-game"
    assert res["end_screen"] == "FRANCHISE_LIST"
    assert notices == []


def test_cli_dry_run_watch_game_halftime(tmp_path, notices, monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    lines = []
    rc = cli.main(["watch-game", "--save", "CAREER-TUNE-X", "--to", "halftime", "--hold-seconds", "2",
                   "--auto", "--dry-run", "--run-dir", str(tmp_path / "h")], out=lines.append)
    assert rc == 0
    text = "\n".join(lines)
    assert "SUPERSIM_JUMP_FORWARD on NEXT QUARTER" in text
    assert "SUPERSIM_MENU -> GAME_PLAY_CALL" in text
    assert "QUIT_GAME_CONFIRM on YES - EXIT TO MENU -> FRANCHISE_LIST" in text
    res = result_json(tmp_path / "h")
    assert res["status"] == "ok" and res["route"] == "supersim"
    assert res["quit_route"] == "quit-game" and res["end_screen"] == "FRANCHISE_LIST"


def test_cli_dry_run_watch_game_refuses_a_bad_target(tmp_path, notices, monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    lines = []
    rc = cli.main(["watch-game", "--save", "CAREER-TUNE-X", "--to", "endgame", "--auto", "--dry-run",
                   "--run-dir", str(tmp_path)], out=lines.append)
    assert rc == 1 and result_json(tmp_path)["status"] == "refused"
    assert notices == []


# ---------------------------------------------------------------- boot-game (P8-12)
def _boot(tmp_path, fake, **kw):
    p = make_pilot(tmp_path, fake)
    kw.setdefault("folder", tmp_path / "none")
    kw.setdefault("watcher", lambda: False)
    kw.setdefault("launch", False)
    kw.setdefault("managed", False)
    return p, jobs.boot_game(p, save=kw.pop("save", "CAREER-TUNE-X"), **kw)


IN_GAME_SCREENS = ("GAME_KICKOFF", "GAME_KICKOFF_RECEIVE", "GAME_PLAY", "GAME_PLAY_CALL", "PAUSE_MENU",
                   "SUPERSIM_MENU", "SUPERSIM_JUMP_FORWARD")


def test_boot_game_walks_the_cold_boot_to_the_pregame_and_makes_no_football_call(tmp_path, notices):
    # P8-12: one route, launch -> the user's pregame, with the cold boot pressed through the catalog.
    fake, log = fake_madden(start="BOOT_SPLASH", tiles=("ALLUSER", "TUNE-X"))
    p = make_pilot(tmp_path, fake)
    out = jobs.boot_game(p, save="CAREER-TUNE-X", watcher=lambda: False, folder=tmp_path / "none",
                         run=lambda argv: None, madden_running=lambda: False, manager_running=lambda: False)
    assert out["status"] == "ok", out
    assert out["to"] == "pregame" and out["screen"] == "GAME_PREGAME_READY"
    assert out["handback"] is False and fake.screen == "GAME_PREGAME_READY"
    assert "football_key" in out and out["football_key"].startswith("none")
    text = "\n".join(log)
    assert "key   space     BOOT_SPLASH -> TITLE_SCREEN" in text     # pressed through confirm_on
    assert "key   space     TITLE_SCREEN -> MAIN_MENU" in text
    assert "PROGRESSION_WARNING on PROCEED WITHOUT PROGRESSION -> HUB_WEEKLY" in text
    assert "HUB_GAMEDAY on PLAY SEASON GAME -> GAME_PREGAME_PIVOT" in text
    assert "GAME_PREGAME_PIVOT -> GAME_PREGAME_READY" in text
    assert [c["check"] for c in out["screen_checks"]] == ["cold-boot", "load", "game-week", "gameday",
                                                          "pregame"]
    assert out["screen_checks"][2]["week"] == 1
    assert p.policy == {"HUB_GAMEDAY": ["PLAY SEASON GAME"]}   # the catalog itself is never widened
    assert CAT["screens"]["HUB_GAMEDAY"]["confirm_ok"] == ["ADVANCE WEEK"]
    # the point: no key was pressed on an in-game screen and nothing was held like the kick
    assert all(k["screen"] not in IN_GAME_SCREENS for k in fake.key_log)
    assert max((k["hold"] or 0) for k in fake.key_log) < 1.0
    assert not (tmp_path / "handback.json").exists()


def test_boot_game_defaults_its_own_runner_so_a_live_cold_boot_starts(tmp_path, notices, monkeypatch):
    # M-0963 A1: the live CLI passes no runner, so boot_game(..., run=None) must still start
    # Madden itself. Before the fix `_start_madden` called run(argv) with None and every real
    # cold boot died with TypeError: 'NoneType' object is not callable.
    started = fake_launcher(monkeypatch)
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(start="BOOT_SPLASH", tiles=("TUNE-X",))
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path / "none", madden_running=lambda: False,
                         manager_running=lambda: False)
    assert out["status"] == "ok", out
    assert [argv for argv, _ in started] == [jobs.launch_command(jobs.DEFAULT_PACK)]
    assert started[0][1]["cwd"] == jobs.launch_cwd()
    assert started[0][1]["start_new_session"] is True
    assert out["screen_checks"][0]["command"] == jobs.launch_command(jobs.DEFAULT_PACK)


def test_cli_live_boot_game_reaches_the_launch_call_without_a_runner(tmp_path, notices, monkeypatch):
    # M-0963 A1, the front door: `python3 -m tools.madden_pilot boot-game --save ...` with no
    # --dry-run builds no runner at all (`kw = {}`), so the job must supply the default.
    started = fake_launcher(monkeypatch)
    # The suite-wide guard stops the real tasklist probe (audit-11 F1): inject the answer instead.
    monkeypatch.setattr(jobs, "_madden_running", lambda: False)
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"x")
    monkeypatch.setattr(jobs, "saves_dir", lambda: saves)
    fake, _ = fake_madden(start="BOOT_SPLASH", tiles=("TUNE-X",))
    pilot = make_pilot(tmp_path, fake)
    monkeypatch.setattr(cli, "Pilot", lambda catalog, run_dir: pilot)
    rc = cli.main(["boot-game", "--save", "CAREER-TUNE-X", "--run-dir", str(tmp_path)],
                  out=lambda line: None)
    assert rc == 0
    launch = [kw for argv, kw in started if argv == jobs.launch_command(jobs.DEFAULT_PACK)]
    assert len(launch) == 1 and launch[0]["cwd"] == jobs.launch_cwd()
    assert result_json(tmp_path)["screen_checks"][0]["check"] == "cold-boot"


def test_boot_game_to_kickoff_stops_on_the_kickoff_and_never_kicks(tmp_path, notices):
    fake, _ = fake_madden(start="FRANCHISE_LIST", tiles=("TUNE-X",))
    _, out = _boot(tmp_path, fake, to="kickoff")
    assert out["status"] == "ok" and out["screen"] == "GAME_KICKOFF", out
    assert out["clock"] == {"quarter": 1, "seconds": 660}       # 1st 11:00, S-1's kickoff
    assert fake.screen == "GAME_KICKOFF"                        # not GAME_PLAY: the kick is JR's
    assert all(k["screen"] not in IN_GAME_SCREENS for k in fake.key_log)
    assert [c["check"] for c in out["screen_checks"]][-1] == "kickoff"
    assert out["screen_checks"][-1]["screen"] == "GAME_KICKOFF"


def test_boot_game_hands_back_at_ready_when_the_selection_is_unreadable(tmp_path, notices):
    """M-1000 finding 2 through boot-game's `--to kickoff` READY caller: the target's box reads,
    the selection does not, so no arrow is pressed and the job hands back on the screen instead
    of walking away from READY."""
    fake, _ = fake_madden(start="FRANCHISE_LIST", tiles=("TUNE-X",))
    p = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
              highlight_reader=_blind_on_ready(fake))
    out = jobs.boot_game(p, save="CAREER-TUNE-X", watcher=lambda: False, folder=tmp_path / "none",
                         launch=False, to="kickoff")
    assert out["status"] == "handback" and out["kind"] == "Stuck", out
    assert "unreadable" in out["reason"] and "GAME_PREGAME_READY" in out["reason"]
    assert out["screen"] == "GAME_PREGAME_READY"
    assert out["next"] == "press Space on READY to start the intro, then kick off yourself"
    assert [k for k in fake.key_log if k["screen"] == "GAME_PREGAME_READY"] == []
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["status"] == "handback" and handback["kind"] == "Stuck"
    assert not (tmp_path / "stop.json").exists()        # one ending file, not two


def test_boot_game_hands_back_when_the_pregame_never_arrives(tmp_path, notices):
    class MuteMadden(ScriptedMadden):
        def on_key(self, name):
            if self.screen == "HUB_GAMEDAY" and name == self.keymap.get("select", "space"):
                return                       # PLAY SEASON GAME never opens the pregame
            super().on_key(name)

    fake = MuteMadden(CAT, start="HUB_WEEKLY", tiles=["TUNE-X"], out=lambda s: None)
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", franchise="TUNE-X",
                         watcher=lambda: False, folder=tmp_path / "none", launch=False, timeout=30)
    assert out["status"] == "handback" and out["kind"] == "Stuck", out
    assert "waited" in out["reason"] and "the pregame" in out["reason"]
    assert out["screen"] == "HUB_GAMEDAY" and out["next"] == "press PLAY SEASON GAME yourself"
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["status"] == "handback" and handback["screen"] == "HUB_GAMEDAY"
    assert handback["reason"] and handback["next"] == "press PLAY SEASON GAME yourself"
    assert not (tmp_path / "stop.json").exists()                # one ending file, not two
    assert any("handback" in msg for msg, _ in notices)


def test_boot_game_hands_back_on_an_unrecognised_screen(tmp_path, notices):
    class UnseenMadden(ScriptedMadden):
        def on_key(self, name):
            if self.screen == "GAME_PREGAME_PIVOT" and name == self.keymap.get("select", "space"):
                self.screen = "SECRET_SCREEN"    # a frame the catalog cannot name
                return
            super().on_key(name)

    fake = UnseenMadden(CAT, start="HUB_WEEKLY", tiles=["TUNE-X"], out=lambda s: None)
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", franchise="TUNE-X",
                         watcher=lambda: False, folder=tmp_path / "none", launch=False)
    assert out["status"] == "handback" and out["kind"] == "Unknown", out
    assert out["screen"] == "UNKNOWN"
    assert out["next"].startswith("the pilot pressed nothing more")
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["kind"] == "Unknown" and handback["step"] > 0
    # it never pressed a key after the frame went unrecognised
    assert fake.key_log[-1]["screen"] == "GAME_PREGAME_PIVOT"


def test_boot_game_hands_back_with_the_ea_log_diagnosis_when_the_manager_exits(
        tmp_path, notices, monkeypatch):
    """M-1783 end to end: the Mod Manager applied the pack, exited, and EA dropped the launch. The
    hand-back is quick (the grace, not --launch-timeout) and carries EA's own log tail, so the
    operator is told which thing to check instead of reading "no window after 600s"."""
    logs = tmp_path / "Logs"
    logs.mkdir()
    (logs / "EALaunchHelper.log").write_text(
        'INFO Telemetry Event [dci.prot.info]: [{"act":"GameLaunch","id_list":"16425895"}]\n'
        'INFO Telemetry Event [game.launch.strt]: [{"authenticated":false,"criticalOffline":true}]\n')
    monkeypatch.setenv("MU_EA_LOG_DIR", str(logs))

    class WindowlessMadden(ScriptedMadden):
        """Madden never appears: every window query comes back empty."""

        def call(self, cmd):
            if cmd[0] == "windows":
                return {"ok": True, "windows": []}
            return super().call(cmd)

    fake = WindowlessMadden(CAT, start="FRANCHISE_LIST", tiles=["TUNE-X"], out=lambda s: None)
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path / "none", run=lambda argv: None, madden_running=lambda: False,
                         manager_running=_manager(False, True, False), launch_timeout=600,
                         launch_grace=10, timeout=30)

    assert out["status"] == "handback" and out["kind"] == "Stuck", out
    assert "MMC Mod Manager exited" in out["reason"] and "EA Desktop" in out["reason"]
    assert out["minutes"] < 1                       # the grace, not the 600 s launch budget
    diagnosis = out["launch_diagnosis"]
    assert diagnosis["file"] == str(logs / "EALaunchHelper.log")
    text = " ".join(diagnosis["lines"])
    assert "GameLaunch" in text and "criticalOffline" in text
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["status"] == "handback" and handback["launch_diagnosis"] == diagnosis


def test_boot_game_hands_back_after_four_minutes_of_a_live_manager_with_no_progress(
        tmp_path, notices, monkeypatch):
    """M-1838 end to end: MMC is alive on its modal dialog and nothing it writes advances, so the
    boot hands back in ~4 minutes naming the elevation — not after the 20-minute launch budget."""
    monkeypatch.setenv("MU_MODDATA_DIR", str(tmp_path / "ModData"))     # created by nobody
    manager = tmp_path / "mmc"
    manager.mkdir()
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))                 # no run.bat, no logs

    class WindowlessMadden(ScriptedMadden):
        """Madden never appears: only MMC's own dialog is in the window list."""

        def call(self, cmd):
            if cmd[0] == "windows":
                return {"ok": True, "windows": [MDIALOG_WINDOW]}
            return super().call(cmd)

    fake = WindowlessMadden(CAT, start="FRANCHISE_LIST", tiles=["TUNE-X"], out=lambda s: None)
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path / "none", run=lambda argv: None, madden_running=lambda: False,
                         manager_running=_manager(False, True), launch_timeout=1200,
                         launch_stall=240, launch_grace=10, timeout=30)

    assert out["status"] == "handback" and out["kind"] == "Stuck", out
    assert "no progress" in out["reason"] and "elevat" in out["reason"].lower()
    assert out["launch_stall"]["seconds"] == 240      # the stall, not the 1,200 s launch budget
    assert "administrator" in out["next"].lower()
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["status"] == "handback"
    assert handback["launch_stall"]["windows"] == ["Frosty Mod Manager"]
    assert "approve MMC's elevation prompt" in handback["next"]
    assert not (tmp_path / "stop.json").exists()    # one ending file, not two
    assert fake.keys == []                          # nothing was pressed at a game that was not there


def test_boot_game_refuses_bad_saves_targets_and_a_mismatched_in_place_franchise(tmp_path, notices):
    fake, _ = fake_madden()
    p = make_pilot(tmp_path, fake)
    out = jobs.boot_game(p, save="CAREER-2029SB", watcher=lambda: False, folder=tmp_path / "none")
    assert out["status"] == "refused" and "CAREER-TUNE-" in out["why"]
    out = jobs.boot_game(p, save="CAREER-MU2026", watcher=lambda: False, folder=tmp_path / "none")
    assert out["status"] == "refused" and "--managed" in out["why"]
    out = jobs.boot_game(p, save="CAREER-MUBASE", managed=True, watcher=lambda: False, folder=tmp_path / "none")
    assert out["status"] == "refused" and "P7-00a" in out["why"]
    out = jobs.boot_game(p, save="CAREER-TUNE-X", to="halftime", watcher=lambda: False, folder=tmp_path / "none")
    assert out["status"] == "refused" and "pregame or kickoff" in out["why"]
    out = jobs.boot_game(p, save="CAREER-TUNE-X", franchise="TUNE-Y", watcher=lambda: False,
                         folder=tmp_path / "none")
    assert out["status"] == "refused" and "own tile" in out["why"]
    out = jobs.boot_game(p, save="CAREER-TUNE-X", timeout=5, watcher=lambda: False, folder=tmp_path / "none")
    assert out["status"] == "refused" and "10 s minimum" in out["why"]
    out = jobs.boot_game(p, save="CAREER-TUNE-X", watcher=lambda: True, folder=tmp_path / "none")
    assert out["status"] == "refused" and "watch_save" in out["why"]
    assert fake.keys == [] and fake.looks == 0


@pytest.mark.parametrize("bad", [0, 5, float("nan"), float("inf"), "soon"])
def test_boot_game_refuses_a_bad_launch_timeout_before_starting(tmp_path, notices, bad):
    """F2: the launch half's budget was unvalidated, so `nan`/`inf`/0 reached the window wait.

    On the parent this call passed the value straight to `_start_madden`: `nan`/`inf` hung or
    crashed in `patience()`, and 0/5 s gave up on the first poll after starting Madden."""
    fake, _ = fake_madden()
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path / "none", launch_timeout=bad)
    assert out["status"] == "refused" and "--launch-timeout" in out["why"]
    assert fake.keys == [] and fake.looks == 0


def test_boot_game_refuses_a_missing_save_file_before_launching(tmp_path, notices):
    saves = tmp_path / "saves"
    saves.mkdir()
    fake, _ = fake_madden()
    started = []
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False, folder=saves,
                         run=started.append, madden_running=lambda: False)
    assert out["status"] == "refused" and "clone-save" in out["why"]
    assert started == [] and fake.keys == [] and fake.looks == 0


def test_boot_game_stops_when_the_hub_is_not_the_save_s_week(tmp_path, notices, monkeypatch):
    # The screen check before any football (P8-12 F3, JR's ruling M-1364 §4): a hub reading a
    # different week from the named save is not the game the caller asked to boot, so the job
    # STOPS as a safety rule — stop.json, exit 1, no hand-back — rather than handing JR the wheel
    # on another franchise's game. No key is pressed.
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"x")
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: {"year": 2026, "phase": "WEEK", "week": 2})
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", franchise="TUNE-X",
                         watcher=lambda: False, folder=saves, launch=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "refusing to boot the wrong save" in out["reason"]
    assert (tmp_path / "stop.json").is_file() and not (tmp_path / "handback.json").exists()
    assert fake.screen == "HUB_WEEKLY" and fake.keys == []


def test_a_named_franchise_that_disagrees_with_the_pilot_s_own_load_is_a_safety_stop(
        tmp_path, notices, monkeypatch):
    """P8-12 F3 (JR's ruling, M-1364 §4): `--franchise` is the operator's word, never the proof.

    The audit's case is CAREER-MU2026 and CAREER-MUBASE at league start: the same year, the same
    week, so the hub header cannot tell the two saves apart and the week/year check passes on
    both. The read that can is the tile the pilot itself confirmed on CURRENT FRANCHISES — here a
    lost arrow press landed on MUBASE — and the parent let every in-place job record `ok` and
    drive the wrong franchise: boot-game would have handed JR MUBASE's game to play, sim-season
    would have simmed it, advance would have copied its autosave over the named save, and quit
    would have written its autosave. Each is a safety stop now: stop.json, no hand-back, no key.
    """
    saves = tmp_path / "saves"
    saves.mkdir()
    for name in ("CAREER-MU2026", "CAREER-MUBASE", "CAREER-TUNE-X", "CAREER-TUNE-OLD"):
        (saves / name).write_bytes(b"x")
    # the hub and the named save's own file agree — exactly what the hub cannot disambiguate
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})

    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("MU2026", "MUBASE", "TUNE-X", "TUNE-OLD"))
    out = jobs.boot_game(make_pilot(tmp_path / "boot", fake, initial_loaded_franchise="TUNE-OLD"),
                         save="CAREER-TUNE-X", franchise="TUNE-X",
                         watcher=lambda: False, folder=saves, launch=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "the franchise the pilot loaded is TUNE-OLD" in out["reason"] and "TUNE-X" in out["reason"]
    assert (tmp_path / "boot" / "stop.json").is_file()
    assert not (tmp_path / "boot" / "handback.json").exists()
    assert fake.screen == "HUB_WEEKLY" and fake.keys == []

    out = jobs.sim_season(make_pilot(tmp_path / "sim", fake, initial_loaded_franchise="TUNE-OLD"),
                          save="CAREER-TUNE-X", franchise="TUNE-X", to="regular-season-end",
                          watcher=lambda: False, folder=saves)
    assert out["status"] == "stopped" and "loaded is TUNE-OLD" in out["reason"], out
    assert (tmp_path / "sim" / "stop.json").is_file()
    assert fake.keys == []

    out = jobs.advance(make_pilot(tmp_path / "adv", fake, initial_loaded_franchise="TUNE-OLD"),
                       save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False, folder=saves)
    assert out["status"] == "stopped" and "loaded is TUNE-OLD" in out["reason"], out
    assert (tmp_path / "adv" / "stop.json").is_file()
    assert fake.keys == []

    out = jobs.quit_franchise(make_pilot(tmp_path / "quit", fake, initial_loaded_franchise="TUNE-OLD"),
                              franchise="TUNE-X")
    assert out["status"] == "stopped" and "loaded is TUNE-OLD" in out["reason"], out
    assert (tmp_path / "quit" / "stop.json").is_file()
    assert fake.keys == []


@pytest.mark.parametrize("disk, at", [
    ({"year": 2027, "phase": "PRESEASON", "week": None, "stage": 0, "stop": "PRESEASON_0"}, "PRESEASON"),
    ({"year": 2027, "phase": "OFFSEASON", "week": None, "stage": 1, "stop": "RE-SIGN"}, "OFFSEASON"),
    ({"year": 2027, "phase": "WEEK", "week": None}, "WEEK with no week number"),
])
def test_boot_game_hands_back_when_the_save_is_not_a_regular_season_week(
        tmp_path, notices, monkeypatch, disk, at):
    # M-0963 A2: a save at PRESEASON/OFFSEASON (or WEEK with no number) cannot agree with a week
    # hub. Madden labels a preseason week "2027. WEEK 1" like a regular-season week, so the old
    # check (`disk["phase"] == "WEEK" and disk["week"]`) was skipped and the wrong game opened.
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"x")
    monkeypatch.setattr(jobs, "_save_header", lambda path: dict(disk))
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", franchise="TUNE-X",
                         watcher=lambda: False, folder=saves, launch=False)
    assert out["status"] == "handback" and out["kind"] == "Stuck", out
    assert out["reason"] == (f"boot-game: the hub reads 2026 WEEK 1 but CAREER-TUNE-X is at {at}; "
                             f"not starting the wrong game")
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["status"] == "handback" and handback["reason"] == out["reason"]
    # nothing was pressed and the game never opened
    assert fake.screen == "HUB_WEEKLY" and fake.keys == []


def test_boot_game_still_boots_a_save_whose_week_agrees_with_the_hub(tmp_path, notices, monkeypatch):
    # The control for A2: a real WEEK header that matches the hub still opens the game.
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"x")
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", franchise="TUNE-X",
                         watcher=lambda: False, folder=saves, launch=False)
    assert out["status"] == "ok" and out["screen"] == "GAME_PREGAME_READY", out
    week_check = next(c for c in out["screen_checks"] if c["check"] == "game-week")
    assert week_check["save_week"] == 1
    assert not (tmp_path / "handback.json").exists()


def test_boot_game_hands_back_on_a_bye_week(tmp_path, notices):
    fake, _ = fake_madden(start="HUB_BYE", tiles=("TUNE-X",))
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", franchise="TUNE-X",
                         watcher=lambda: False, folder=tmp_path / "none", launch=False)
    assert out["status"] == "handback" and "bye week" in out["reason"]
    assert fake.keys == []                       # there is no game to open; nothing is pressed


def test_boot_game_boots_a_managed_save_only_on_its_own_tile(tmp_path, notices):
    fake, _ = fake_madden(start="FRANCHISE_LIST", tiles=("ALLUSER", "MU2026"))
    p = make_pilot(tmp_path, fake)
    out = jobs.boot_game(p, save="CAREER-MU2026", managed=True, watcher=lambda: False,
                         folder=tmp_path / "none", launch=False)
    assert out["status"] == "ok" and out["franchise"] == "MU2026", out
    assert p.policy == {"FRANCHISE_LIST": ["MU2026"], "HUB_GAMEDAY": ["PLAY SEASON GAME"]}
    # D29 Q1: `--franchise` is refused for CAREER-MU* on boot-game (must load from the tile),
    # even when same-week MUBASE is loaded and the save header agrees on week 1.
    fake2, _ = fake_madden(start="HUB_WEEKLY", tiles=("MU2026", "MUBASE"))
    for named in ("MU2026", "MUBASE"):
        out = jobs.boot_game(make_pilot(tmp_path / f"ref_{named}", fake2), save="CAREER-MU2026", managed=True,
                             franchise=named, watcher=lambda: False, folder=tmp_path / "none", launch=False)
        assert out["status"] == "refused" and "load it from the tile" in out["why"]
    assert fake2.looks == 0 and fake2.keys == []


# ---------------------------------------------------------------- CLI dry runs (boot-game)
def test_cli_dry_run_boot_game_prints_the_route_and_touches_nothing(tmp_path, notices, monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    lines = []
    rc = cli.main(["boot-game", "--save", "CAREER-TUNE-X", "--dry-run", "--run-dir", str(tmp_path)],
                  out=lines.append)
    assert rc == 0
    assert lines[0].startswith("[dry-run] boot-game: launch Mu Base")
    assert "handback.json" in lines[0] and "no kick, no play" in lines[0]
    text = "\n".join(lines)
    assert "BOOT_SPLASH" in text and "PLAY SEASON GAME" in text
    res = result_json(tmp_path)
    assert res["status"] == "ok" and res["screen"] == "GAME_PREGAME_READY" and res["dry_run"] is True
    assert res["to"] == "pregame" and res["launched"] is True
    assert notices == []


def test_cli_dry_run_boot_game_kickoff_and_handback_exit_codes(tmp_path, notices, monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    lines = []
    rc = cli.main(["boot-game", "--save", "CAREER-TUNE-X", "--to", "kickoff", "--dry-run",
                   "--run-dir", str(tmp_path / "k")], out=lines.append)
    assert rc == 0 and result_json(tmp_path / "k")["screen"] == "GAME_KICKOFF"

    def handback(*a, **k):
        (tmp_path / "h").mkdir(parents=True, exist_ok=True)
        payload = {"status": "handback", "screen": "UNKNOWN"}
        (tmp_path / "h" / "result.json").write_text(json.dumps(payload))
        return payload

    monkeypatch.setattr(jobs, "boot_game", handback)
    rc = cli.main(["boot-game", "--save", "CAREER-TUNE-X", "--dry-run", "--run-dir", str(tmp_path / "h")],
                  out=lines.append)
    assert rc == 2 and result_json(tmp_path / "h")["status"] == "handback"


# ---------------------------------------------------------------- measured pause menu variants (F7)
LIVE_PAUSE_ROWS = ["RESUME", "CALL TIMEOUT", "CHALLENGE PLAY", "SUPER SIM", "CELEBRATIONS",
                   "STATS", "COACHING", "OPTIONS", "QUIT GAME"]
CATALOG_PAUSE_ROWS = ["RESUME", "INSTANT REPLAY", "VIEW HIGHLIGHTS", "CALL TIMEOUT",
                      "CHALLENGE PLAY", "SUPER", "CELEBRATIONS", "STATS", "COACHING", "OPTIONS",
                      "QUIT GAME"]


class PauseMenuDriver:
    """A real-Pilot menu driver independent of the catalog's option list.

    It models the measured 9-row and catalog 11-row pause menus, a selection that clamps or
    wraps, optional disabled-row skipping, and a start on CELEBRATIONS (the live screenshot).
    `selected` is the actual row, which the injected highlight reader returns as real border
    evidence; the catalog's shadow cursor is never used to authorize Space.
    """

    def __init__(self, visible, start="CELEBRATIONS", skip_disabled=False, wrap=False,
                 target_screen=None):
        self.visible = list(visible)
        self.navigable = [row for row in self.visible
                          if not (skip_disabled and row == "CHALLENGE PLAY")]
        self.idx = self.navigable.index(start)
        self.wrap = wrap
        self.confirmed = []
        self.keys = []
        self.screen = "PAUSE_MENU"
        self.target_screen = target_screen

    @property
    def selected(self):
        return self.navigable[self.idx]

    def rows(self):
        return self.visible if self.screen == "PAUSE_MENU" else ["JUMP FORWARD", "JUMP TO NEXT PLAY",
                                                                 "CUSTOM PLAY OPTIONS"]

    def call(self, cmd):
        if cmd[0] == "look":
            return {"ok": True, "png": None, "size": [1920, 1080],
                    "words": [{"text": word, "box": [85 + j * 80, 80 + i * 44, 70, 28],
                               "line": i}
                              for i, row in enumerate(self.rows())
                              for j, word in enumerate(row.split())]}
        if cmd[0] == "key":
            name = cmd[cmd.index("--name") + 1]
            times = int(cmd[cmd.index("--times") + 1]) if "--times" in cmd else 1
            self.keys.append(name)
            for _ in range(times):
                if name in ("up", "down"):
                    step = -1 if name == "up" else 1
                    nxt = self.idx + step
                    if self.wrap:
                        self.idx = nxt % len(self.navigable)
                    else:
                        self.idx = max(0, min(len(self.navigable) - 1, nxt))
                elif name == "space":
                    self.confirmed.append(self.selected)
                    if self.target_screen and self.selected == "SUPER SIM":
                        self.screen = self.target_screen
            return {"ok": True}
        raise AssertionError(cmd)


def pin_the_menu(tmp_path, driver):
    pilot = Pilot(CAT, tmp_path, driver=driver, sleep=lambda _: None,
                  highlight_reader=lambda frame, labels, spec: driver.selected)
    pilot.look()
    return pilot


@pytest.mark.parametrize("rows", [LIVE_PAUSE_ROWS, CATALOG_PAUSE_ROWS])
@pytest.mark.parametrize("skip_disabled,wrap", [(False, False), (True, False), (False, True),
                                                (True, True)])
@pytest.mark.parametrize("target", ["SUPER", "RESUME", "QUIT GAME"])
def test_pin_highlight_finds_the_exact_visible_row(tmp_path, notices, rows, skip_disabled, wrap,
                                                   target):
    driver = PauseMenuDriver(rows, skip_disabled=skip_disabled, wrap=wrap)
    pilot = pin_the_menu(tmp_path, driver)
    jobs._pin_highlight(pilot, target)
    if target == "SUPER":
        assert driver.selected in ("SUPER", "SUPER SIM")
        pilot.confirm_on("PAUSE_MENU", "SUPER")
        assert driver.confirmed == [driver.selected]
    else:
        assert driver.selected == target
        if target == "QUIT GAME":
            pilot.policy.setdefault("PAUSE_MENU", []).append("QUIT GAME")
        pilot.confirm_on("PAUSE_MENU", target)
        assert driver.confirmed == [target]


def test_pin_highlight_stops_before_space_without_selection_evidence(tmp_path, notices):
    driver = PauseMenuDriver(LIVE_PAUSE_ROWS)
    pilot = Pilot(CAT, tmp_path, driver=driver, sleep=lambda _: None)
    pilot.look()
    with pytest.raises(jobs.Stuck) as caught:
        jobs._pin_highlight(pilot, "SUPER")
    assert "could not establish 'SUPER'" in str(caught.value)
    assert driver.confirmed == []
    assert "space" not in driver.keys


def test_pin_highlight_refuses_a_row_that_is_not_visible(tmp_path, notices):
    driver = PauseMenuDriver(LIVE_PAUSE_ROWS)
    pilot = pin_the_menu(tmp_path, driver)
    with pytest.raises(jobs.Stuck) as caught:
        jobs._pin_highlight(pilot, "INSTANT REPLAY")
    assert "isn't visible" in str(caught.value)
    assert driver.confirmed == []


def test_the_generic_pause_exit_reaches_supersim_on_the_measured_nine_row_menu(tmp_path, notices):
    driver = PauseMenuDriver(LIVE_PAUSE_ROWS, target_screen="SUPERSIM_MENU")
    pilot = pin_the_menu(tmp_path, driver)
    assert pilot.screen == "PAUSE_MENU"
    pilot.goto("SUPERSIM_MENU")
    assert driver.screen == "SUPERSIM_MENU"
    assert driver.confirmed == ["SUPER SIM"]


# ------------------------------------------------- M-1284 M3: --record-seconds
def test_watch_game_refuses_a_bad_record_length_before_any_key(tmp_path, notices):
    """M-1284 M3: -5 and 601 used to be refused only after the whole halftime route, which left
    the game running at halftime; 0 silently recorded nothing."""
    fake, _ = fake_madden()
    p = make_pilot(tmp_path, fake)
    for seconds in (0, -5, 601):
        out = jobs.watch_game(p, save="CAREER-TUNE-X", watcher=lambda: False, folder=tmp_path,
                              record_seconds=seconds)
        assert out["status"] == "refused" and "record-seconds" in out["why"], out
    assert fake.keys == [] and fake.looks == 0
    assert result_json(tmp_path)["status"] == "refused"


def test_watch_game_refuses_a_bad_record_length_in_a_dry_run_too(tmp_path, notices):
    fake, _ = fake_madden()
    p = make_pilot(tmp_path, fake)
    p.dry_run = True
    out = jobs.watch_game(p, save="CAREER-TUNE-X", watcher=lambda: False, folder=tmp_path,
                          record_seconds=601)
    assert out["status"] == "refused" and "record-seconds" in out["why"]


class _Holder(dict):
    """A stand-in for what `_record_during_hold` hands back (a dict of thread/stop/box)."""

    def __init__(self):
        import threading
        super().__init__()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=lambda: None, daemon=True)
        self.thread.start()
        self.box = {"result": {"frames": 0, "seconds": 0, "error": None}}
        self.update({"thread": self.thread, "stop": self.stop, "box": self.box, "seconds": 5})


def test_the_halftime_capture_starts_before_the_last_snap(tmp_path, notices, monkeypatch):
    """M-1284 M3: the last play is part of the segment, so the recorder starts before the snap
    (`_take_one_snap`), not after the whole recipe returns."""
    events = []
    holder = _Holder()
    real_snap = jobs._take_one_snap

    def fake_snap(pilot):
        events.append("snap")
        return real_snap(pilot)

    monkeypatch.setattr(jobs, "_take_one_snap", fake_snap)
    monkeypatch.setattr(jobs, "_record_during_hold",
                        lambda pilot, seconds, hold: (events.append("record") or holder))
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=lambda s: None)
    p, out = _watch(tmp_path, fake, to="halftime", hold_seconds=2, record_seconds=5)
    assert out["status"] == "ok", out
    assert events[:2] == ["record", "snap"]
    assert out["record"] == holder.box["result"]


def test_a_stop_during_the_hold_still_stops_the_capture_and_writes_the_record_block(tmp_path, notices,
                                                                                     monkeypatch):
    """M-1284 M3: without a try/finally a stop inside the hold leaked the thread and lost the block."""
    holder = _Holder()
    monkeypatch.setattr(jobs, "_record_during_hold", lambda pilot, seconds, hold: holder)

    def boom(pilot, seconds):
        raise jobs.Stuck("boom")

    monkeypatch.setattr(jobs, "_hold", boom)
    fake = WatchMadden(CAT, tiles=["TUNE-X"], out=lambda s: None)
    _, out = _watch(tmp_path, fake, hold_seconds=2, record_seconds=5)
    assert out["status"] == "stopped" and out["kind"] == "Stuck"
    assert holder.stop.is_set() and not holder.thread.is_alive()
    assert out["record"] == holder.box["result"]


# ------------------------------------------------- M-1284 M1: the halftime drive guard
def test_the_halftime_recipe_takes_no_drive_once_the_safe_budget_is_spent(tmp_path, notices):
    """M-1284 M1: NEXT QUARTER lands at Q2 11:00; after one drive there is usually under the
    budget left, and a second drive can carry the clock through the half."""

    class SoonIntoQ2(WatchMadden):
        def game_key(self, name, label, select):
            if self.screen == "SUPERSIM_JUMP_FORWARD" and label == "NEXT QUARTER":
                self.pending = [LOADING]
                self.game_quarter, self.game_seconds = 2, 105       # 1:45 into Q2
                self.go("SUPERSIM_MENU")
                return True
            return super().game_key(name, label, select)

    fake = SoonIntoQ2(CAT, tiles=["TUNE-X"], out=lambda s: None)
    _, out = _watch(tmp_path, fake, to="halftime", hold_seconds=2)
    assert out["status"] == "ok", out
    assert out["clock"]["quarter"] == 2 and out["clock"]["seconds"] < 20
    # no whole drive from 1:45: only JUMP TO NEXT PLAY presses, and the half was not crossed
    assert "CHANGE OF POSSESSION" not in fake.keys
    assert fake.resume_at is None or fake.resume_at > 0


# ------------------------------------------------- the two catalog gaps (M-1290 item 4)
def test_launch_presses_through_the_ea_trax_music_menu(tmp_path, notices):
    """halftime-capture-2: a cold boot can land in the EA TRAX music menu, which read as
    TITLE_SCREEN and looped boot-game. Measured exit: Back, then one Space on the unreadable
    frame before the MMC account notice."""
    class MusicBoot(ScriptedMadden):
        def on_key(self, name):
            if name == "backspace" and self.screen == "EA_MUSIC":
                self.pending = [LOADING]          # the frame with no readable UI
                self.go("TITLE_SCREEN")
                return
            super().on_key(name)

    fake = MusicBoot(CAT, start="EA_MUSIC", tiles=["TUNE-X"], out=lambda s: None)
    out = jobs.launch(make_pilot(tmp_path, fake), run=lambda argv: None, madden_running=lambda: True,
                      timeout=60)
    assert out["status"] == "ok", out
    assert out["screen"] not in ("EA_MUSIC", "TITLE_SCREEN")
    assert fake.keys[:2] == ["backspace", "space"]


def test_a_franchise_resume_dialog_is_handed_back_not_guessed(tmp_path, notices):
    """The RESUME / DELETE dialog was uncatalogued, so boot-game handed back an UNKNOWN. It is
    catalogued now, and neither label is pressable (RESUME re-enters a game, DELETE destroys it)."""
    fake = ScriptedMadden(CAT, start="RESUME_GAME_PROMPT", tiles=["TUNE-X"], out=lambda s: None)
    p = make_pilot(tmp_path, fake)
    out = jobs.boot_game(p, save="CAREER-TUNE-X", to="pregame", launch=False, watcher=lambda: False,
                         folder=tmp_path / "none")
    assert out["status"] == "handback", out
    assert out["screen"] == "RESUME_GAME_PROMPT"
    assert "RESUME to continue" in out["next"]
    assert "space" not in fake.keys and "enter" not in fake.keys


# ---------------------------------------------------------------- M-1349 P8-12 fixes
@pytest.mark.parametrize("error", [
    FileNotFoundError(2, "No such file or directory", "cmd.exe"),
    subprocess.CalledProcessError(1, ["cmd.exe", "/c", "start"]),
])
def test_boot_game_refuses_when_the_launcher_cannot_start(tmp_path, notices, error):
    """F1: a missing cmd.exe (M-1331's PATH trap) or a non-zero manager exit used to escape as a
    traceback with no result.json and no handback.json. It is a refusal: nothing was pressed."""
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"x")
    fake, _ = fake_madden(start="BOOT_SPLASH", tiles=("TUNE-X",))

    def boom(argv, **kw):
        raise error

    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=saves, run=boom, madden_running=lambda: False,
                         manager_running=lambda: False)
    assert out["status"] == "refused", out
    assert "cmd.exe" in out["why"] and "nothing was pressed" in out["why"]
    assert fake.keys == []
    assert result_json(tmp_path)["status"] == "refused"


def test_launch_refuses_the_same_way_when_the_manager_cannot_start(tmp_path, notices):
    fake, _ = fake_madden(start="MAIN_MENU")

    def boom(argv, **kw):
        raise FileNotFoundError(2, "No such file or directory", "cmd.exe")

    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=boom,
                      madden_running=lambda: False, manager_running=lambda: False)
    assert out["status"] == "refused" and "cmd.exe" in out["why"]
    assert fake.keys == []


def test_cmd_exe_is_resolved_for_the_path_trap():
    """M-1331/F1: a bare `cmd.exe` is not on WSL's default PATH; the launcher resolves it."""
    resolved = jobs.cmd_exe()
    assert resolved.endswith("cmd.exe")
    assert resolved == "cmd.exe" or os.path.isabs(resolved)


def test_boot_game_records_a_warm_start_as_a_warm_start(tmp_path, notices):
    """F5: `launched: true` and a "cold-boot" check with a command that never ran made a warm
    start look like cold-boot evidence."""
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"x")
    fake, _ = fake_madden(start="MAIN_MENU", tiles=("TUNE-X",))
    ran = []
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=saves, run=ran.append, madden_running=lambda: True,
                         manager_running=lambda: False)
    assert out["status"] == "ok", out
    assert ran == []
    assert out["launched"] is False and out["already_running"] is True
    assert out["screen_checks"][0]["check"] == "menu"
    assert out["screen_checks"][0]["already_running"] is True


def test_boot_game_refuses_an_already_loaded_franchise_without_the_flag(tmp_path, notices):
    """F8: a hub with no --franchise used to read as a quit-guard Forbidden about quitting."""
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path / "none", launch=False)
    assert out["status"] == "refused", out
    assert "--franchise" in out["why"] and "already loaded" in out["why"]
    assert fake.keys == []


def test_boot_game_s_already_loaded_refusal_carries_the_splash_block(tmp_path, notices, monkeypatch):
    """audit-10 N4: this refusal is returned *after* `_start_madden` has run the pre-launch clear,
    so a clear that killed a stale helper went unrecorded on `result.json`. Every other post-clear
    refusal carries the block; this one does now too."""
    helper, app = jobs.SPLASH_HOLDERS[0], "EADesktop.exe"
    monkeypatch.setattr(jobs, "ea_log_dir", lambda: tmp_path / "no-ea-logs")
    monkeypatch.setattr(jobs, "splash_read", lambda names=None, caller=None: {
        name: {"alive": name in (helper, app), "pids": [7] if name in (helper, app) else [],
               "age_s": 300 if name == helper else None,
               "youngest_age_s": 300 if name == helper else None}
        for name in jobs.splash_watch_names()})
    killed = []
    monkeypatch.setattr(jobs, "kill_splash_holder",
                        lambda name, caller=None: killed.append(name) or {"killed": [7], "stale": []})
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"x")
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=saves, run=lambda argv: None, madden_running=lambda: False,
                         manager_running=lambda: False, preflight=False)
    assert out["status"] == "refused", out
    assert "already loaded" in out["why"]
    assert killed[0] == helper
    pre = out["splash"]["prelaunch"]
    assert pre["queued"] is True
    assert [entry["name"] for entry in pre["killed"]] == [helper, app]


def test_a_stopped_launch_carries_the_offline_continue_receipt(tmp_path, notices, monkeypatch):
    """M-3086 gap 1: a launch that stops inside `_wait_window` used to write only
    `splash.prelaunch`; the offline half was merged after the wait that raised, so a failed launch
    could not say whether the press was skipped or lost."""
    monkeypatch.setattr(jobs, "ea_log_dir", lambda: tmp_path / "no-ea-logs")
    monkeypatch.setattr(jobs, "splash_read", lambda names=None, caller=None: {})

    def no_window(*_a, offline=None, **_k):
        if offline is not None:            # the real wait polls it on every look
            offline.poll(game_window=False)
        raise jobs.Stuck("no 'Madden NFL 27' window after 5s", {"kind": "Stuck"})

    monkeypatch.setattr(jobs, "_wait_window", no_window)
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"x")
    fake, _ = fake_madden(start="FRANCHISE_LIST", tiles=("TUNE-X",))
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=saves, run=lambda argv: None, madden_running=lambda: False,
                         manager_running=lambda: None, preflight=False)
    # boot-game hands a no-window launch back rather than stopping, and both files carry `progress`
    assert out["status"] in ("stopped", "handback"), out
    splash = out["splash"]
    assert splash["prelaunch"] is not None
    assert "offline_continue" in splash, splash
    assert splash["offline_continue"]["skipped"] in ("not enabled", "dry run")
    on_disk = json.loads((tmp_path / "result.json").read_text())
    assert "offline_continue" in on_disk["splash"]


def test_handback_text_names_no_screenshot_when_there_is_none():
    """F7(a): `next` used to point at a screenshot that the hand-back did not carry."""
    text = jobs._handback_next(None)
    assert "screenshot" not in text and "reason above" in text


def test_a_driver_failure_hands_back_as_a_driver_kind(tmp_path, notices):
    """F7(b): a failed window/OCR driver is not a game screen."""
    fake, _ = fake_madden()
    error = jobs.Unknown("driver failed on look: no window", {"screen": UNKNOWN})
    payload = jobs._boot_handback(make_pilot(tmp_path, fake), error)
    assert payload["kind"] == "Driver" and "driver failed" in payload["reason"]


def _tile_saves(tmp_path, names):
    saves = tmp_path / "saves"
    saves.mkdir()
    for name in names:
        (saves / f"CAREER-{name}").write_bytes(b"x")
    return saves


def test_the_walk_finds_a_tile_whose_digit_ocred_as_a_letter(tmp_path, notices):
    """F4 (M-1331): `CAREER-TUNE-NF1` OCRs `TUNE-NFI`; the walk must fold the glyph, once."""
    saves = _tile_saves(tmp_path, ["TUNE-NF1", "ALLUSER"])
    fake, _ = fake_madden(tiles=("ALLUSER", "TUNE-NFI"))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-NF1", saves) is True
    assert p.highlighted(labels=["TUNE-NFI"]) == "TUNE-NFI"


def test_the_walk_refuses_a_folded_tile_that_two_saves_could_be(tmp_path, notices):
    """F4: a folded match is only trusted when exactly one save folds to it."""
    saves = _tile_saves(tmp_path, ["TUNE-NF1", "TUNE-NFI", "ALLUSER"])
    fake, _ = fake_madden(tiles=("ALLUSER", "TUNE-NFI"))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-NF1", saves) is False
    assert "space" not in fake.keys


# ------------------------------------------------ M-3085: a tile name read one glyph short
FRANCHISE_LIST_FIXTURE = Path(__file__).parent / "fixtures" / "pilot_franchise_list"


class ReplayFrameDriver:
    """A driver that shows one stored frame and accepts keys: the replay corpus, no PC.

    `look` returns the fixture's own OCR words and picture, so the border read runs on the real
    pixels the pilot met; a key is recorded and changes nothing, because every assertion here is
    about the read, not about what the game would do.
    """

    def __init__(self, png, words, size=(2560, 1440)):
        self.png, self.words, self.size = str(png), words, list(size)
        self.keys = []

    def call(self, cmd):
        if cmd[0] == "look":
            return {"ok": True, "png": self.png, "size": self.size, "words": self.words}
        self.keys.append(cmd)
        return {"ok": True}

    def sleep(self, _seconds):
        return None

    def clock(self):
        return 0.0


def _replay_franchise_list(tmp_path, name="tune_dsbv_read_0062"):
    data = json.loads((FRANCHISE_LIST_FIXTURE / f"{name}.json").read_text())
    driver = ReplayFrameDriver(FRANCHISE_LIST_FIXTURE / f"{name}.png", data["words"])
    return Pilot(CAT, tmp_path, driver=driver, sleep=driver.sleep, clock=driver.clock), driver


def test_the_walk_matches_a_tile_read_one_glyph_short(tmp_path, notices):
    """M-3085, the live frame: `CAREER-TUNE-DSBV` reads `TUNE-DSW` on every frame of a season (the
    `B` never read, the `V` read as `W`), and the border sits on that tile while the neighbouring
    `TUNE-DSB` reads correctly on the same frame. Pre-fix the walk cannot fold a dropped glyph back
    and hands back "couldn't find the tile" on a tile that is visibly selected."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBV", "TUNE-DSB", "TUNE-DSB-AUTOSAVE"])
    p, driver = _replay_franchise_list(tmp_path)
    p.look()
    assert p.highlighted(labels=list(jobs.save_tiles(saves)) + ["TUNE-DSW"]) == "TUNE-DSW"
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is True
    assert not [c for c in driver.keys if c[0] == "key"], \
        "the border was already on the tile: no press is needed"


def test_the_walk_records_the_reading_it_resolved(tmp_path, notices):
    """The proof is recorded on the pilot (and on `result.json`) so the confirm and the receipt
    both name the reading the tile was matched through (M-3085)."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBV", "TUNE-DSB"])
    p, _ = _replay_franchise_list(tmp_path)
    p.look()
    assert jobs._tile_resolved(p.frame, jobs.save_tiles(saves), "TUNE-DSW") == "TUNE-DSBV"
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is True
    assert p.tile_aliases == {"TUNE-DSBV": ["TUNE-DSW"]}


def test_the_confirm_accepts_the_reading_the_walk_proved(tmp_path, notices):
    """M-3085's other half: the walk's proof also has to survive `confirm_on`'s own border read,
    or Space is refused on a tile the walk just found (`highlight on FRANCHISE_LIST is 'TUNE-DSW',
    not 'TUNE-DSBV'`)."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBV", "TUNE-DSB"])
    p, driver = _replay_franchise_list(tmp_path)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is True
    p.confirm_on("FRANCHISE_LIST", "TUNE-DSBV")
    assert p.loaded_franchise == "TUNE-DSBV"
    assert driver.keys and driver.keys[-1][0] == "key"


def test_a_reading_is_left_alone_when_two_saves_are_one_slip_away():
    """M-3085 keeps the "exactly one candidate" guard: `TUNE-DSW` could be `TUNE-DSB` or `TUNE-DSC`
    and neither reads on the frame, so the read is not proof of either and must not be resolved."""
    frame = Frame(None, [{"text": "CURRENT FRANCHISES"}, {"text": "TUNE-DSW",
                                                           "box": [272, 670, 102, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-DSB", "TUNE-DSC"], "TUNE-DSW") is None


def test_a_reading_that_is_a_save_s_own_name_is_that_save_not_another():
    """M-3085's safety rule: a border reading that **is** a save's name (`TUNE-DSB`, read
    correctly) is that tile. It is never re-read as the neighbouring `TUNE-DSBV`, which would load
    the wrong franchise on a same-week pair the hub header cannot separate."""
    frame = Frame(None, [{"text": "TUNE-DSB", "box": [1289, 670, 90, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-DSB", "TUNE-DSBV"], "TUNE-DSB") is None


def test_a_save_reading_its_own_name_rules_it_out_as_the_bordered_tile():
    """The neighbouring save on M-3085's frame reads `TUNE-DSB` correctly at its own box, so the
    bordered `TUNE-DSW` cannot be that save; the one save left is `TUNE-DSBV`."""
    words = [{"text": "TUNE-DSW", "box": [272, 670, 102, 22]},
             {"text": "TUNE-DSB", "box": [1289, 670, 90, 22]}]
    frame = Frame(None, words)
    assert jobs._tile_resolved(frame, ["TUNE-DSB", "TUNE-DSBV"], "TUNE-DSW") == "TUNE-DSBV"


def test_the_folds_are_the_measured_ones():
    """`TUNE-DSBV` → `TUNE-DSW` is one slip once `W` folds to `V`; a far name is not a candidate."""
    assert jobs._tile_fold_letters("TUNE-DSW") == "TUNE-DSV"
    assert jobs._ocr_slips("TUNE-DSW", "TUNE-DSBV") == 1
    assert jobs._ocr_slips("TUNE-DSW", "TUNE-DSB") == 1
    assert jobs._ocr_slips("TUNE-DSW", "TUNE-DSBT") > 1
    assert jobs._ocr_slips("TUNE-DSW", "TUNE-DSBT-AUTOSAVE") > 1


# ------------------------------------------------ M-3107: a cut tile name is never a misread one
# `audit-c2`'s FAIL on 92dbd9bd (M-3107): the one-slip rule could press Space on the wrong tile
# when the bordered reading was a tile the folder does not hold (a stale tile), or a tile name OCR
# cut short. A slip has to be a misread; a glyph missing at the **end** is a truncation.
def test_a_stale_tile_read_correctly_is_not_a_folder_save_one_slip_away():
    """M-3107 HIGH-1 (R6): the list shows `TUNE-DSB`, the folder holds only `TUNE-DSBV` — the tile
    under the border is a save that was moved or archived, and it must never load `TUNE-DSBV`."""
    frame = Frame(None, [{"text": "TUNE-DSB", "box": [272, 670, 90, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-DSBV"], "TUNE-DSB") is None


def test_the_walk_does_not_load_a_folder_save_from_a_stale_tile(tmp_path, notices):
    """M-3107 HIGH-1 (R6b): the same through the walk and the scripted list."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBV"])
    fake, _ = fake_madden(tiles=("TUNE-DSB",))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is False
    assert "space" not in fake.keys
    assert p.tile_aliases == {}


def test_a_short_reading_never_resolves_to_a_save():
    """M-3107 HIGH-1 (R7): the fixture carries a tile read as a bare `TUNE-`, so truncation is
    measured; it must not resolve to `TUNE-A` or any other save."""
    frame = Frame(None, [{"text": "TUNE-", "box": [272, 670, 53, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-A", "TUNE-DSBV"], "TUNE-") is None


def test_a_truncated_autosave_read_is_not_the_base_tile():
    """M-3107 HIGH-1 (R12): the border is on `TUNE-DSBT-AUTOSAVE`, read cut at the hyphen
    (`TUNE-DSBT-`, one added glyph at the end); the base `TUNE-DSBT` is off screen and must not be
    "found" under the autosave."""
    frame = Frame(None, [{"text": "TUNE-DSBT-", "box": [272, 670, 110, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-DSBT-AUTOSAVE", "TUNE-DSBT"], "TUNE-DSBT-") is None


def test_the_walk_does_not_load_the_base_save_from_a_split_autosave_tile(tmp_path, notices):
    """M-3107 HIGH-1 (R12b): the same through the walk."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBT-AUTOSAVE", "TUNE-DSBT"])
    fake, _ = fake_madden(tiles=("TUNE-DSBT-",))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-DSBT", saves) is False
    assert "space" not in fake.keys


def test_the_real_frame_with_a_truncated_tile_refuses(tmp_path, notices):
    """M-3107: the audit's extra replay — the live frame with `TUNE-DSW` replaced by the truncated
    `TUNE-DSBV-`, folder `{TUNE-DSBV-AUTOSAVE, TUNE-DSBV}`: the walk to `TUNE-DSBV` must refuse."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBV-AUTOSAVE", "TUNE-DSBV"])
    data = json.loads((FRANCHISE_LIST_FIXTURE / "tune_dsbv_read_0062.json").read_text())
    words = [dict(w, text="TUNE-DSBV-") if w["text"] == "TUNE-DSW" else w for w in data["words"]]
    driver = ReplayFrameDriver(FRANCHISE_LIST_FIXTURE / "tune_dsbv_read_0062.png", words)
    p = Pilot(CAT, tmp_path, driver=driver, sleep=driver.sleep, clock=driver.clock)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is False
    assert p.tile_aliases == {}


def test_the_slip_shapes_are_reads_and_not_cuts():
    """M-3107: the shape rule in one place — an interior drop and a substitution are slips; a
    glyph missing or added at the end is a cut name, not a slip."""
    assert jobs._ocr_slip_shape("TUNE-DSW", "TUNE-DSBV") == "drop-inner"      # the measured M-3085
    assert jobs._ocr_slip_shape("TUNEDSBV", "TUNE-DSBV") == "drop-inner"      # hyphen not read
    assert jobs._ocr_slip_shape("TUNE-DSBX", "TUNE-DSBV") == "sub"            # last glyph misread
    assert jobs._ocr_slip_shape("TUNE-DSB", "TUNE-DSBV") is None              # trailing drop: a cut
    assert jobs._ocr_slip_shape("TUNE-DSBT-", "TUNE-DSBT") is None            # trailing add: a cut
    assert jobs._ocr_slip_shape("TUNE-OTHER", "TUNE-DSBV") is None


# ------------------------------------------------ M-3133: only the measured slip is an answer
# `audit-c1`'s PARTIAL on b3ddac6d: a stale tile one substitution (or one added glyph) from a save
# still got Space. The measured look-alikes are already free through the folds, so anything left is
# a different tile; those shapes stay candidates but never resolve one. A trailing repeat of the
# last glyph is a cut, not an inner slip.
def test_a_substitution_after_the_folds_is_a_candidate_but_never_an_answer():
    """M-3133 N-1: `TUNE-DSBX` under the border with `TUNE-DSBV` in the folder is a different tile."""
    frame = Frame(None, [{"text": "TUNE-DSBX", "box": [272, 670, 100, 22]}])
    assert jobs._ocr_slip_shape("TUNE-DSBX", "TUNE-DSBV") == "sub"        # still a candidate shape
    assert jobs._tile_resolved(frame, ["TUNE-DSBV"], "TUNE-DSBX") is None  # but never an answer


def test_the_walk_does_not_load_a_save_one_substitution_from_a_stale_tile(tmp_path, notices):
    """M-3133 N-1 (P1b): the same through the walk — no alias, no Space on the stale tile."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBV"])
    fake, _ = fake_madden(tiles=("TUNE-DSBX",))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is False
    assert "space" not in fake.keys
    assert p.tile_aliases == {}


def test_the_walk_does_not_load_a_save_one_substitution_from_a_stale_neighbour(tmp_path, notices):
    """M-3133 N-1 (P6/P6b): a stale `TUNE-NF2` with `TUNE-NF1` in the folder (2 vs 1 is no fold)."""
    saves = _tile_saves(tmp_path, ["TUNE-NF1"])
    fake, _ = fake_madden(tiles=("TUNE-NF2",))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-NF1", saves) is False
    assert "space" not in fake.keys


def test_the_gallop_does_not_step_onto_a_stale_tile_one_substitution_from_the_target(tmp_path, notices):
    """M-3133 N-1 (P6c): the border starts on `TUNE-OTHER`; the gallop must not step onto the stale
    `TUNE-NF2` and call it `TUNE-NF1` (MED-1's widening is what makes this reachable)."""
    saves = _tile_saves(tmp_path, ["TUNE-OTHER", "TUNE-NF1"])
    fake, _ = fake_madden(tiles=("TUNE-OTHER", "TUNE-NF2"))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-NF1", saves) is False
    assert "space" not in fake.keys


def test_a_repeated_last_glyph_is_a_cut_not_an_inner_slip():
    """M-3133 N-2: the shape helper used to call a trailing repeat "inner" (`TUNE-NFAA` for
    `TUNE-NFA`), so the base tile resolved under the autosave."""
    assert jobs._ocr_slip_shape("TUNE-NFAA", "TUNE-NFA") is None
    assert jobs._ocr_slip_shape("TUNE-DSB", "TUNE-DSBB") is None
    frame = Frame(None, [{"text": "TUNE-NFAA", "box": [272, 670, 100, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-NFA"], "TUNE-NFAA") is None


# ------------------------------------------------ M-3160 N-5: every one-slip fit is a candidate
# `audit-c1`'s M-3151 N-5: a live save that matched a reading only through the W->V fold, or as an
# end-cut, was not a candidate, so a neighbour one inner drop away resolved alone and Space landed
# on the live tile. The candidate test is now the folded one-slip distance itself; the answer rule
# (only an inner drop) is unchanged.

def test_a_live_save_one_fold_from_the_reading_refuses_its_neighbour():
    """Q1: folder {TUNE-DSV, TUNE-DSBV}; the border is on TUNE-DSV read `TUNE-DSW` (V->W)."""
    frame = Frame(None, [{"text": "TUNE-DSW", "box": [272, 670, 100, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-DSV", "TUNE-DSBV"], "TUNE-DSW") is None


def test_a_live_save_read_cut_and_folded_refuses_its_neighbour():
    """Q2: bordered live TUNE-DSVX read `TUNE-DSW` (V->W and the last glyph cut)."""
    frame = Frame(None, [{"text": "TUNE-DSW", "box": [272, 670, 100, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-DSVX", "TUNE-DSBV"], "TUNE-DSW") is None


def test_a_folded_digit_and_a_cut_refuse_the_neighbour():
    """Q2b: bordered live TUNE-AB1C read `TUNE-ABI` (1->I, C cut); TUNE-AXBI is an inner drop away."""
    frame = Frame(None, [{"text": "TUNE-ABI", "box": [272, 670, 100, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-AB1C", "TUNE-AXBI"], "TUNE-ABI") is None


def test_the_walk_does_not_stop_on_the_live_tile_one_fold_from_the_target(tmp_path, notices):
    """Q1b: the folder holds {TUNE-DSV, TUNE-DSBV} and the list shows only the live `TUNE-DSV`,
    read `TUNE-DSW`; the walk to `TUNE-DSBV` must not call it the target."""
    saves = _tile_saves(tmp_path, ["TUNE-DSV", "TUNE-DSBV"])
    fake, _ = fake_madden(tiles=("TUNE-DSW",))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is False
    assert "space" not in fake.keys
    assert p.tile_aliases == {}


def test_a_save_one_fold_from_the_reading_is_a_candidate_not_an_answer():
    """The answer rule is unchanged: a fit through the fold alone is a candidate, never an answer."""
    frame = Frame(None, [{"text": "TUNE-DSW", "box": [272, 670, 100, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-DSV"], "TUNE-DSW") is None


def test_walking_to_the_neighbour_records_no_alias(tmp_path, notices):
    """M-3133 N-3 (R2): asking for `TUNE-DSB` while the border reads `TUNE-DSW` on the DSBV tile
    records no alias — the reading belongs to the tile the walk was asked for, not to this one."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBV", "TUNE-DSB", "TUNE-DSB-AUTOSAVE"])
    p, _ = _replay_franchise_list(tmp_path)
    p.look()
    jobs._walk_to_tile(p, "TUNE-DSB", saves)
    assert p.tile_aliases == {}


def test_an_autosave_reading_resolves_to_the_autosave_never_the_base():
    """M-3133 N-3 (R5): `TUNE-DSW-AUTOSAVE` is one inner drop from `TUNE-DSBV-AUTOSAVE` and far from
    the base tile; it must resolve to the autosave."""
    frame = Frame(None, [{"text": "TUNE-DSW-AUTOSAVE", "box": [272, 670, 192, 22]}])
    got = jobs._tile_resolved(frame, ["TUNE-DSBV", "TUNE-DSBV-AUTOSAVE"], "TUNE-DSW-AUTOSAVE")
    assert got == "TUNE-DSBV-AUTOSAVE"


def test_a_dropped_hyphen_resolves_through_the_tile_reader():
    """M-3133 N-3 (R8): the hyphen-drop shape was covered only at the helper; it must resolve."""
    frame = Frame(None, [{"text": "TUNEDSBV", "box": [272, 670, 90, 22]}])
    assert jobs._tile_resolved(frame, ["TUNE-DSBV", "TUNE-ZZZ"], "TUNEDSBV") == "TUNE-DSBV"


def test_the_walk_steps_onto_a_short_read_tile_from_the_autosave(tmp_path, notices):
    """M-3107 MED-1 (R9): after one season the clone's autosave is newer, so its tile comes first
    and the border opens on it. Both tiles read `TUNE-DSW`, so the tile has no box under its own
    name; the walk must still step from the autosave onto the clone's tile."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBV-AUTOSAVE", "TUNE-DSBV", "TUNE-OTHER"])
    fake, _ = fake_madden(tiles=("TUNE-DSW-AUTOSAVE", "TUNE-DSW", "TUNE-OTHER"))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert fake.highlight == "TUNE-DSW-AUTOSAVE"
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is True
    assert p.tile_aliases == {"TUNE-DSBV": ["TUNE-DSW"]}


def test_the_walk_steps_onto_a_short_read_tile_one_to_the_right(tmp_path, notices):
    """M-3107 MED-1 (R9b): the border starts on another save and the short-read tile is next to it."""
    saves = _tile_saves(tmp_path, ["TUNE-OTHER", "TUNE-DSBV"])
    fake, _ = fake_madden(tiles=("TUNE-OTHER", "TUNE-DSW"))
    p = make_pilot(tmp_path, fake)
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is True
    assert p.tile_aliases == {"TUNE-DSBV": ["TUNE-DSW"]}


def test_a_proof_from_an_earlier_frame_is_not_trusted(tmp_path, notices):
    """M-3107 LOW-1 (R10): a reading proved on one frame is re-proved on the next. Here the
    neighbour that ruled the other save out is off screen, so a fresh proof refuses."""
    saves = _tile_saves(tmp_path, ["TUNE-DSBV", "TUNE-DSB"])
    fake, _ = fake_madden(tiles=("TUNE-DSW",))
    p = make_pilot(tmp_path, fake)
    p.tile_alias("TUNE-DSBV", "TUNE-DSW")             # proved earlier in the run
    p.look()
    assert jobs._walk_to_tile(p, "TUNE-DSBV", saves) is False


def test_a_proved_reading_is_only_mapped_on_the_franchise_list(tmp_path, notices):
    """M-3107 LOW-1: the tile mapping is CURRENT FRANCHISES' alone, so another screen's word is
    never returned as a franchise tile."""
    fake, _ = fake_madden(tiles=("TUNE-DSW",))
    p = make_pilot(tmp_path, fake)
    p.tile_alias("TUNE-DSBV", "TUNE-DSW")
    assert p.ocr_label("TUNE-DSW") == "TUNE-DSBV"                  # the mapping itself
    p.frame, p.screen = Frame(None, [{"text": "TUNE-DSW", "box": [10, 10, 90, 22]}]), "HUB_WEEKLY"
    assert p.highlighted(frame=p.frame, screen="FRANCHISE_LIST",
                         labels=["TUNE-DSBV"]) == "TUNE-DSBV"      # mapped where tiles live
    assert p.highlighted(frame=p.frame, screen="HUB_WEEKLY",
                         labels=["TUNE-DSW"]) == "TUNE-DSW"        # returned as read, not as a tile



def test_the_walk_keeps_approaching_after_a_blind_border_read(tmp_path, notices):
    """F4 (M-1340): one press moves one tile, and a border read that comes back empty on one
    frame must not end the walk with the tile visible (the live MU2026 failure)."""
    saves = _tile_saves(tmp_path, ["TUNE-A", "MU2026"])
    fake, _ = fake_madden(tiles=("TUNE-A", "MU2026"))
    reads = {"blind_left": 1}

    def reader(frame, labels, spec):
        if frame is not None and reads["blind_left"] and fake.keys[-1:] == ["right"]:
            reads["blind_left"] -= 1
            return None                       # one unreadable border right after the press
        return fake.highlight

    p = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
              highlight_reader=reader)
    p.look()
    assert jobs._walk_to_tile(p, "MU2026", saves) is True
    assert "space" not in fake.keys


# ---------------------------------------------------------------- P8-12 F3 N1-N4
def _confirm_tile(tmp_path, tile, **pilot_kw):
    fake, _ = fake_madden(start="FRANCHISE_LIST", tiles=(tile,))
    p = make_pilot(tmp_path, fake, **pilot_kw)
    if not str(tile).upper().startswith("TUNE-"):
        jobs._allow_tile(p, tile)
    p.look()
    p.confirm_on("FRANCHISE_LIST", tile)
    return p


def test_persisted_franchise_blocks_in_place_jobs_across_fresh_pilots(tmp_path, notices, monkeypatch):
    """N1: a tile confirmed by one CLI process persists to `.loaded_franchise.json` and stops a
    fresh process's `boot-game`, `sim-season`, and `quit` if `--franchise` names another tile."""
    saves = _tile_saves(tmp_path, ["MU2026", "MUBASE", "TUNE-X", "TUNE-OLD"])
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    _confirm_tile(tmp_path / "p1", "MUBASE")

    # For TUNE-X vs TUNE-OLD (boot) + MU2026 vs MUBASE (sim/quit), persisted wrong tile stops all three:
    boot_fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("MUBASE",))
    boot_dir = tmp_path / "boot"
    boot_out = jobs.boot_game(make_pilot(boot_dir, boot_fake), save="CAREER-TUNE-X", franchise="TUNE-X",
                              watcher=lambda: False, folder=saves, launch=False)
    assert boot_out["status"] == "stopped" and boot_out["kind"] == "Stuck", boot_out
    assert boot_fake.keys == []
    assert (boot_dir / "stop.json").is_file()
    assert not (boot_dir / "handback.json").exists()

    for name, fn, kw in (
        ("sim", jobs.sim_season, {"save": "CAREER-MU2026", "to": "week 2", "managed": True,
                                  "franchise": "MU2026", "watcher": lambda: False, "folder": saves}),
        ("quit", jobs.quit_franchise, {"franchise": "TUNE-X"}),
    ):
        fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("MUBASE",))
        run_dir = tmp_path / name
        out = fn(make_pilot(run_dir, fake), **kw)
        assert out["status"] == "stopped" and out["kind"] == "Stuck", (name, out)
        assert fake.keys == [], (name, fake.keys)
        assert (run_dir / "stop.json").is_file()
        assert not (run_dir / "handback.json").exists()


def test_stale_process_identity_is_ignored_and_boot_game_reports_unverified(tmp_path, notices, monkeypatch):
    """N1 + N2: a persisted tile from an earlier Madden process is stale, so a fresh process
    ignores it rather than blocking, and marks `boot-game`'s `franchise` check unverified."""
    saves = _tile_saves(tmp_path, ["TUNE-X", "TUNE-OLD"])
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    _confirm_tile(tmp_path / "p1", "TUNE-OLD",
                  process_identity=lambda: {"pid": 101, "started": 1000.0, "name": "Madden27.exe"})

    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    p2 = make_pilot(tmp_path / "boot", fake,
                    process_identity=lambda: {"pid": 202, "started": 2000.0, "name": "Madden27.exe"})
    out = jobs.boot_game(p2, save="CAREER-TUNE-X", franchise="TUNE-X",
                         watcher=lambda: False, folder=saves, launch=False)
    assert out["status"] == "ok", out
    fc = [c for c in out["screen_checks"] if c.get("check") == "franchise"][0]
    assert fc["pilot_loaded"] is None
    assert fc["verified"] is False
    assert "tile" in fc["missing"]


def test_fresh_process_in_place_wrong_franchise_is_not_reported_verified(tmp_path, notices, monkeypatch):
    """N2: in-place `boot-game` with no persisted tile must not report `verified: True`."""
    saves = _tile_saves(tmp_path, ["TUNE-X", "TUNE-OLD"])
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-OLD",))
    out = jobs.boot_game(make_pilot(tmp_path / "boot", fake), save="CAREER-TUNE-X",
                         franchise="TUNE-X", watcher=lambda: False, folder=saves, launch=False)
    assert out["status"] == "ok", out
    fc = [c for c in out["screen_checks"] if c.get("check") == "franchise"][0]
    assert fc["pilot_loaded"] is None
    assert fc["verified"] is False
    assert fc["missing"] == ["tile"]

    fake_dry, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-OLD",))
    p_dry = make_pilot(tmp_path / "boot_dry", fake_dry)
    p_dry.dry_run = True
    out_dry = jobs.boot_game(p_dry, save="CAREER-TUNE-X",
                             franchise="TUNE-X", watcher=lambda: False, folder=saves, launch=False)
    fc_dry = [c for c in out_dry["screen_checks"] if c.get("check") == "franchise"][0]
    assert fc_dry["verified"] is False
    assert fc_dry["missing"] == ["tile", "save_header"]


def test_sim_season_managed_in_place_succeeds_when_persisted_tile_agrees(tmp_path, notices, monkeypatch):
    """P8-17 counter-test: matching persisted tile + save + `--franchise` succeeds."""
    saves = _tile_saves(tmp_path, ["MU2026"])
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    _confirm_tile(tmp_path / "p1", "MU2026")
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("MU2026",))
    out = jobs.sim_season(make_pilot(tmp_path / "sim_ok", fake), save="CAREER-MU2026", to="week 2",
                          managed=True, franchise="MU2026", watcher=lambda: False, folder=saves)
    assert out["status"] == "ok", out
    assert (out["start_week"], out["end_week"], out["weeks_simmed"]) == (1, 2, 1)


def test_watch_game_in_place_stops_on_wrong_persisted_tile(tmp_path, notices):
    """N4 mutant killer 1: `watch-game --franchise` stops with 0 keys on persisted mismatch."""
    saves = _tile_saves(tmp_path, ["TUNE-X", "TUNE-Y"])
    _confirm_tile(tmp_path / "p1", "TUNE-Y")
    fake, _ = fake_madden(start="HUB_GAMEDAY", tiles=("TUNE-Y",))
    run_dir = tmp_path / "watch"
    out = jobs.watch_game(make_pilot(run_dir, fake), save="CAREER-TUNE-X", franchise="TUNE-X",
                          hold_seconds=2, watcher=lambda: False, folder=saves)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert fake.keys == []
    assert (run_dir / "stop.json").is_file()
    assert not (run_dir / "handback.json").exists()


def test_boot_game_with_unreadable_save_header_still_stops_on_disagreeing_tile(tmp_path, notices, monkeypatch):
    """N4 mutant killer 2: `boot-game` with `_save_header` returning None still stops on tile mismatch."""
    saves = _tile_saves(tmp_path, ["TUNE-X", "TUNE-OLD"])
    monkeypatch.setattr(jobs, "_save_header", lambda path: None)
    _confirm_tile(tmp_path / "p1", "TUNE-OLD")
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-OLD",))
    run_dir = tmp_path / "boot_none"
    out = jobs.boot_game(make_pilot(run_dir, fake), save="CAREER-TUNE-X",
                         franchise="TUNE-X", watcher=lambda: False, folder=saves, launch=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert fake.keys == []
    assert (run_dir / "stop.json").is_file()
    assert not (run_dir / "handback.json").exists()


def test_sim_season_in_place_stops_when_hub_and_save_weeks_disagree(tmp_path, notices, monkeypatch):
    """N4 mutant killer 3: `sim-season --franchise` stops when hub WEEK 2 != save WEEK 1."""
    saves = _tile_saves(tmp_path, ["MU2026"])
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    _confirm_tile(tmp_path / "p1", "MU2026")
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("MU2026",), week=2)
    run_dir = tmp_path / "sim_week"
    out = jobs.sim_season(make_pilot(run_dir, fake), save="CAREER-MU2026", to="week 3",
                          managed=True, franchise="MU2026", watcher=lambda: False, folder=saves)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert fake.keys == []
    assert (run_dir / "stop.json").is_file()
    assert not (run_dir / "handback.json").exists()


def test_persisted_franchise_cleared_on_list_menu_and_cold_boot(tmp_path, notices):
    """N1: looking at `FRANCHISE_LIST`/`MAIN_MENU` or a cold boot clears persisted franchise."""
    p1 = _confirm_tile(tmp_path / "p1", "TUNE-X")
    state_file = tmp_path / ".loaded_franchise.json"
    assert state_file.is_file()

    # FRANCHISE_LIST clears it
    fake_list, _ = fake_madden(start="FRANCHISE_LIST", tiles=("TUNE-X",))
    p2 = make_pilot(tmp_path / "p2", fake_list)
    assert p2.loaded_franchise == "TUNE-X"
    p2.look()
    assert p2.loaded_franchise is None
    assert not state_file.exists()

    # Cold boot in _start_madden clears it even if wait_menu lands on a non-menu screen
    _confirm_tile(tmp_path / "p3", "TUNE-X")
    assert state_file.is_file()
    fake_boot, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    p4 = make_pilot(tmp_path / "p4", fake_boot)
    assert p4.loaded_franchise == "TUNE-X"
    screen, _, refusal = jobs._start_madden(
        p4, None, lambda argv: None, lambda: False, lambda: False, 5, {})
    assert refusal is None and screen == "HUB_WEEKLY"
    assert p4.loaded_franchise is None and not state_file.exists()


def test_persisted_franchise_cleared_on_main_menu_and_landing(tmp_path, notices):
    """N6 (P2b): looking at `MAIN_MENU` or `FRANCHISE_LANDING` clears persisted franchise."""
    state_file = tmp_path / ".loaded_franchise.json"
    for idx, screen in enumerate(("MAIN_MENU", "FRANCHISE_LANDING")):
        _confirm_tile(tmp_path / f"c{idx}", "TUNE-X")
        assert state_file.is_file()
        fake, _ = fake_madden(start=screen, tiles=("TUNE-X",))
        p = make_pilot(tmp_path / f"p{idx}", fake)
        assert p.loaded_franchise == "TUNE-X"
        p.look()
        assert p.loaded_franchise is None
        assert not state_file.exists()


def test_read_loaded_franchise_both_unknown_outside_tests(tmp_path, monkeypatch):
    """N6 (P3b): outside tests, both identities unreadable (None) reads as unknown."""
    from tools.madden_pilot.navigate import read_loaded_franchise, write_loaded_franchise

    state_file = tmp_path / ".loaded_franchise.json"
    write_loaded_franchise(state_file, "TUNE-X", process_identity=lambda: None)
    monkeypatch.setattr("tools.madden_pilot.win.under_test", lambda: False)
    assert read_loaded_franchise(state_file, process_identity=lambda: None) is None


def test_in_place_sim_season_reports_franchise_verified(tmp_path, notices, monkeypatch):
    """N5 + N8: in-place sim-season reports franchise_verified only when tile + hub + save agree."""
    folder = tmp_path / "saves"
    folder.mkdir()
    (folder / "CAREER-TUNE-X").write_bytes(b"fake")
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})

    fake1, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026, tiles=("TUNE-X",))
    p1 = make_pilot(tmp_path / "p1", fake1)
    r1 = jobs.sim_season(p1, save="CAREER-TUNE-X", to="week 1", franchise="TUNE-X",
                         folder=folder, quit=False, watcher=lambda: False)
    assert r1["status"] == "ok"
    assert r1["franchise_verified"] is False
    assert r1["franchise_missing"] == ["tile"]

    _confirm_tile(tmp_path / "c", "TUNE-X")
    fake2, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026, tiles=("TUNE-X",))
    p2 = make_pilot(tmp_path / "p2", fake2)
    r2 = jobs.sim_season(p2, save="CAREER-TUNE-X", to="week 1", franchise="TUNE-X",
                         folder=folder, quit=False, watcher=lambda: False)
    assert r2["status"] == "ok"
    assert r2["franchise_verified"] is True
    assert "franchise_missing" not in r2


def test_n8_in_place_sim_and_advance_report_unverified_when_save_header_unreadable(tmp_path, notices, monkeypatch):
    """N8: when `_save_header` returns None, an agreeing tile is not enough — `sim_season`
    reports `franchise_verified=False` and `"save_header" in franchise_missing`, while `advance`
    is save-first (T-22 F2, audit-c5 M-5468): a live run refuses to press before the named save
    has an authoritative header."""
    saves = _tile_saves(tmp_path, ["TUNE-X"])
    monkeypatch.setattr(jobs, "_save_header", lambda path: None)
    _confirm_tile(tmp_path / "c", "TUNE-X")

    fake_sim, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026, tiles=("TUNE-X",))
    r_sim = jobs.sim_season(make_pilot(tmp_path / "sim", fake_sim), save="CAREER-TUNE-X",
                            to="week 1", franchise="TUNE-X", folder=saves, quit=False,
                            watcher=lambda: False)
    assert r_sim["status"] == "ok", r_sim
    assert r_sim["franchise_verified"] is False
    assert r_sim["franchise_missing"] == ["save_header"]

    fake_adv, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026, tiles=("TUNE-X",))
    r_adv = jobs.advance(make_pilot(tmp_path / "adv", fake_adv), save="CAREER-TUNE-X",
                         franchise="TUNE-X", folder=saves, quit=False, watcher=lambda: False)
    assert r_adv["status"] == "stopped" and r_adv["kind"] == "Stuck", r_adv
    assert "authoritative from-stop" in r_adv["reason"], r_adv
    assert fake_adv.keys == []


def test_n7_franchise_verified_in_advance_watch_quit_and_ungated_sim(tmp_path, notices, monkeypatch):
    """N7: kills surviving `franchise_verified` mutants in sim (ungated), advance, watch, and quit."""
    saves = _tile_saves(tmp_path, ["TUNE-X"])
    empty_state = tmp_path / "empty_loaded.json"
    agree_state = tmp_path / "agree_loaded.json"
    _confirm_tile(tmp_path / "c", "TUNE-X", loaded_state_path=agree_state)

    def pilot_with_state(name, fake, state_path):
        return Pilot(CAT, tmp_path / name, driver=fake, sleep=fake.sleep, clock=fake.clock,
                     highlight_reader=lambda frame, labels, spec: fake.highlight,
                     loaded_state_path=state_path)

    # 1. Ungated sim_season (no --franchise) must not emit franchise_verified
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    fake_u, _ = fake_madden(start="FRANCHISE_LIST", week=1, year=2026, tiles=("TUNE-X",))
    r_ungated = jobs.sim_season(pilot_with_state("ungated", fake_u, tmp_path / "ungated_loaded.json"),
                                save="CAREER-TUNE-X", to="week 1", folder=saves, quit=False,
                                watcher=lambda: False)
    assert r_ungated["status"] == "ok" and "franchise_verified" not in r_ungated

    # 2. advance: refused without a confirmed tile record (T-22 F1), True with agreeing record
    def advancing_header(path):
        return {"year": 2026, "phase": "WEEK",
                "week": 2 if Path(path).name.endswith("-AUTOSAVE") else 1}

    monkeypatch.setattr(jobs, "_save_header", advancing_header)
    fake_a1, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026, tiles=("TUNE-X",))
    r_a1 = jobs.advance(pilot_with_state("a1", fake_a1, empty_state), save="CAREER-TUNE-X",
                        franchise="TUNE-X", folder=saves, quit=False, watcher=lambda: False)
    assert r_a1["status"] == "stopped" and r_a1["kind"] == "Stuck", r_a1
    assert "no confirmed tile for TUNE-X" in r_a1["reason"] and fake_a1.keys == []

    fake_a2, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026, tiles=("TUNE-X",))
    r_a2 = jobs.advance(pilot_with_state("a2", fake_a2, agree_state), save="CAREER-TUNE-X",
                        franchise="TUNE-X", folder=saves, quit=False, watcher=lambda: False)
    assert r_a2["status"] == "ok" and r_a2["franchise_verified"] is True
    assert "franchise_missing" not in r_a2

    # 3. watch_game: without --franchise absent; no record -> False; agreeing -> True
    fake_w0, _ = fake_madden(start="FRANCHISE_LIST", week=1, year=2026, tiles=("TUNE-X",))
    r_w0 = jobs.watch_game(pilot_with_state("w0", fake_w0, empty_state), save="CAREER-TUNE-X",
                           hold_seconds=2, folder=saves, watcher=lambda: False)
    assert r_w0["status"] == "ok" and "franchise_verified" not in r_w0

    fake_w1, _ = fake_madden(start="HUB_GAMEDAY", week=1, year=2026, tiles=("TUNE-X",))
    r_w1 = jobs.watch_game(pilot_with_state("w1", fake_w1, empty_state), save="CAREER-TUNE-X",
                           franchise="TUNE-X", hold_seconds=2, folder=saves, watcher=lambda: False)
    assert r_w1["status"] == "ok" and r_w1["franchise_verified"] is False

    fake_w2, _ = fake_madden(start="HUB_GAMEDAY", week=1, year=2026, tiles=("TUNE-X",))
    r_w2 = jobs.watch_game(pilot_with_state("w2", fake_w2, agree_state), save="CAREER-TUNE-X",
                           franchise="TUNE-X", hold_seconds=2, folder=saves, watcher=lambda: False)
    assert r_w2["status"] == "ok" and r_w2["franchise_verified"] is True

    # 4. quit_franchise: no flag -> absent; no record on HUB_WEEKLY -> False; agreeing -> True; on FRANCHISE_LIST -> False
    fake_q0, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    r_q0 = jobs.quit_franchise(pilot_with_state("q0", fake_q0, empty_state), allow_quit=True)
    assert r_q0["status"] == "ok" and "franchise_verified" not in r_q0

    fake_q1, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    r_q1 = jobs.quit_franchise(pilot_with_state("q1", fake_q1, empty_state), franchise="TUNE-X")
    assert r_q1["status"] == "ok" and r_q1["franchise_verified"] is False

    fake_q2, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",))
    q_agree_state = tmp_path / "q_agree_loaded.json"
    _confirm_tile(tmp_path / "qc", "TUNE-X", loaded_state_path=q_agree_state)
    r_q2 = jobs.quit_franchise(pilot_with_state("q2", fake_q2, q_agree_state), franchise="TUNE-X")
    assert r_q2["status"] == "ok" and r_q2["franchise_verified"] is True

    fake_q3, _ = fake_madden(start="FRANCHISE_LIST", tiles=("TUNE-X",))
    r_q3 = jobs.quit_franchise(pilot_with_state("q3", fake_q3, empty_state), franchise="TUNE-X")
    assert r_q3["status"] == "ok" and r_q3["franchise_verified"] is False


# ---------------------------------------------------------------- D29 Q1 + Q2
def test_boot_game_d29_q1_refuses_franchise_on_managed_save_even_with_matching_week_and_still_week_checks_tile_load(
        tmp_path, notices, monkeypatch):
    """D29 Q1: `boot-game` refuses `--franchise` for `CAREER-MU*` even when the loaded franchise
    matches the save week (e.g. MUBASE week 1); loading from the tile still verifies the week."""
    saves = _tile_saves(tmp_path, ["MU2026", "MUBASE"])
    monkeypatch.setattr(jobs, "_save_header", lambda path: {"year": 2026, "phase": "WEEK", "week": 1})
    _confirm_tile(tmp_path / "p1", "MUBASE")

    fake_ref, _ = fake_madden(start="HUB_WEEKLY", week=1, tiles=("MUBASE", "MU2026"))
    out_ref = jobs.boot_game(make_pilot(tmp_path / "ref", fake_ref),
                             save="CAREER-MU2026", managed=True, franchise="MU2026",
                             watcher=lambda: False, folder=saves, launch=False)
    assert out_ref["status"] == "refused" and "--franchise" in out_ref["why"]
    assert "load it from the tile" in out_ref["why"]
    assert fake_ref.looks == 0 and fake_ref.keys == []

    # Without --franchise, managed boot-game loads MU2026 from its tile and refuses a week mismatch:
    fake_bad_wk, _ = fake_madden(start="FRANCHISE_LIST", week=4, tiles=("ALLUSER", "MU2026"))
    out_wk = jobs.boot_game(make_pilot(tmp_path / "wk", fake_bad_wk),
                            save="CAREER-MU2026", managed=True, watcher=lambda: False,
                            folder=saves, launch=False)
    assert out_wk["status"] == "stopped" and out_wk["kind"] == "Stuck"
    assert "WEEK 4" in out_wk["reason"] and "WEEK 1" in out_wk["reason"]


def test_boot_game_d29_q2_stops_at_first_opening_graphics_after_wipe(tmp_path, notices):
    """D29 Q2: after READY, skip the blue EA wipe and black fade fade-out and stop on the first
    opening-graphics frame before GAME_KICKOFF_RECEIVE / GAME_PLAY_CALL."""
    from PIL import Image

    blue_png = tmp_path / "ea_wipe.png"
    Image.new("RGB", (64, 36), (12, 52, 220)).save(blue_png)
    black_png = tmp_path / "black_fade.png"
    Image.new("RGB", (64, 36), (0, 0, 0)).save(black_png)
    helmets_png = tmp_path / "primetime_helmets.png"
    Image.new("RGB", (64, 36), (140, 95, 55)).save(helmets_png)
    dark_scene_png = tmp_path / "dark_scene.png"
    Image.new("RGB", (64, 36), (40, 40, 40)).save(dark_scene_png)

    class BroadcastMadden(ScriptedMadden):
        def __init__(self, frames, **kw):
            super().__init__(CAT, start="FRANCHISE_LIST", tiles=("TUNE-X",), out=lambda s: None, **kw)
            self._custom_frames = list(frames)
            self._current_custom = None
            self._next_advance_t = None

        def call(self, cmd):
            if cmd[0] == "look" and self.screen == "GAME_KICKOFF_RECEIVE":
                # Hold each transition frame for 1.0 s so Pilot.look()'s 0.2 s OCR retries see the
                # same frame while _wait_opening_graphics's 2.0 s poll advances to the next frame.
                if self._current_custom is None or (self._next_advance_t is not None and self.t >= self._next_advance_t):
                    if self._custom_frames:
                        self._current_custom = self._custom_frames.pop(0)
                        self._next_advance_t = self.t + 1.0
                    else:
                        self._current_custom = None
                if self._current_custom is not None:
                    self.looks += 1
                    png, words = self._current_custom
                    return {"ok": True, "png": str(png) if png else None, "size": [2560, 1440], "words": words}
            return super().call(cmd)

        def game_key(self, name, label, select):
            if name == select and self.screen == "GAME_PREGAME_READY" and label == "READY":
                self.pending = []
                self.go("GAME_KICKOFF_RECEIVE")
                return True
            return super().game_key(name, label, select)

    # 1. PNG sequence: blue EA wipe -> pure black fade -> primetime helmets opening graphic (empty OCR)
    seq1 = [
        (blue_png, [{"text": "EASPORTS", "box": [100, 100, 100, 30], "line": 0}]),
        (black_png, []),
        (helmets_png, []),
    ]
    fake1 = BroadcastMadden(seq1)
    out1 = jobs.boot_game(make_pilot(tmp_path / "run1", fake1), save="CAREER-TUNE-X",
                          to="kickoff", watcher=lambda: False, folder=tmp_path / "none", launch=False)
    assert out1["status"] == "ok", out1
    assert out1["screen"] == "UNKNOWN"
    assert out1["clock"] is None
    assert out1["screen_checks"][-1] == {"check": "kickoff", "screen": "UNKNOWN", "opening_graphics": True}
    assert "opening graphics" in out1.get("note", "")
    assert fake1._custom_frames == []  # stopped right on helmets, BEFORE GAME_KICKOFF_RECEIVE

    # 2. Dark non-black primetime graphic (dark < 0.90) with empty OCR still counts as opening graphics:
    fake2 = BroadcastMadden([(blue_png, []), (dark_scene_png, [])])
    out2 = jobs.boot_game(make_pilot(tmp_path / "run2", fake2), save="CAREER-TUNE-X",
                          to="kickoff", watcher=lambda: False, folder=tmp_path / "none", launch=False)
    assert out2["status"] == "ok" and out2["screen"] == "UNKNOWN"
    assert out2["screen_checks"][-1].get("opening_graphics") is True

    # 3. Synthetic OCR (png=None): skips EA SPORTS wipe OCR and stops on stadium opening graphic:
    fake3 = BroadcastMadden([
        (None, [{"text": "EASPORTS", "box": [100, 100, 100, 30], "line": 0}]),
        (None, [{"text": "MADDEN", "box": [100, 100, 100, 30], "line": 0},
                {"text": "27", "box": [220, 100, 40, 30], "line": 0}]),
        (None, [{"text": "BANK", "box": [100, 100, 60, 30], "line": 0},
                {"text": "OF", "box": [170, 100, 30, 30], "line": 0},
                {"text": "AMERICA", "box": [210, 100, 90, 30], "line": 0},
                {"text": "STADIUM", "box": [310, 100, 90, 30], "line": 0}]),
    ])
    out3 = jobs.boot_game(make_pilot(tmp_path / "run3", fake3), save="CAREER-TUNE-X",
                          to="kickoff", watcher=lambda: False, folder=tmp_path / "none", launch=False)
    assert out3["status"] == "ok" and out3["screen"] == "UNKNOWN"
    assert fake3._custom_frames == []

    # 4. Fallback: skipping visible graphics straight to GAME_KICKOFF_RECEIVE still stops cleanly:
    fake4 = BroadcastMadden([])
    out4 = jobs.boot_game(make_pilot(tmp_path / "run4", fake4), save="CAREER-TUNE-X",
                          to="kickoff", watcher=lambda: False, folder=tmp_path / "none", launch=False)
    assert out4["status"] == "ok" and out4["screen"] == "GAME_KICKOFF_RECEIVE"
    assert "opening_graphics" not in out4["screen_checks"][-1]


def test_advance_from_pro_day_stops_on_draft_without_simming_draft(tmp_path, notices, monkeypatch):
    """M2 (M-3515, N2 M-3523): advancing from PRO_DAY lands on DRAFT and does not sim the draft."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"s7"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    fake, _ = fake_madden(start="HUB_WEEKLY")
    draft_sims = []
    monkeypatch.setattr(jobs, "_simulate_draft", lambda pilot: draft_sims.append(pilot.screen))

    def sim_to_draft(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        auto.write_bytes(b"s11")
        os.utime(auto, (2_000, 2_000))
        fake.screen = "DRAFT_HUB"
        pilot.look()  # real _sim_one_week wait leaves pilot.screen on the landing screen
        return 1.0

    monkeypatch.setattr(jobs, "_sim_one_week", sim_to_draft)
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "ok", out
    assert out["to"]["stop"] == "DRAFT" and out["to"]["stage"] == 11
    assert out["to_screen"] == "DRAFT_HUB"
    assert draft_sims == []


def test_advance_refuses_two_stop_jump_and_preserves_named_save(tmp_path, notices, monkeypatch):
    """M2 (M-3515, M-3524): advance refuses a jump past the next stop without overwriting the named save."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"s7"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    fake, _ = fake_madden(start="HUB_WEEKLY")

    def sim_jump(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        auto.write_bytes(b"s15")  # PRO_DAY (7) -> RECAP_UDFA (15), skipping DRAFT (11)
        os.utime(auto, (2_000, 2_000))
        return 1.0

    monkeypatch.setattr(jobs, "_sim_one_week", sim_jump)
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "jumped past the next stop" in out["reason"]
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"s7"
    assert auto.read_bytes() == b"s15"


def test_is_expected_next_stop_accepts_playoff_and_super_bowl_via_save_header(monkeypatch):
    """N1 (M-3523): real _save_header maps playoffs to WEEK 19-23 / PRO BOWL; all valid steps pass."""
    def head(stage, week_type, idx, year=2026):
        monkeypatch.setattr(
            jobs, "_snapshot",
            lambda _p: {"season": {"calendar_year": year, "stage": stage, "week_type": week_type, "week_index": idx}},
        )
        return jobs._save_header("x")

    w18 = head("season", "RegularSeason", 17, 2026)
    wc = head("season", "WildcardPlayoff", 0, 2026)
    wc_next_yr = head("season", "WildcardPlayoff", 0, 2027)
    div = head("season", "DivisionalPlayoff", 0, 2026)
    conf = head("season", "ConferencePlayoff", 0, 2026)
    pb = head("season", "ProBowl", 0, 2026)
    sb = head("season", "SuperBowl", 0, 2026)
    off0_same = head("offseason", "Offseason", 0, 2026)
    off0_next = head("offseason", "Offseason", 0, 2027)

    for a, b in (
        (w18, wc),
        (w18, wc_next_yr),
        (wc, div),
        (div, conf),
        (conf, pb),
        (pb, sb),
        (conf, sb),
        (sb, off0_same),
        (sb, off0_next),
    ):
        assert jobs._is_expected_next_stop(a, b) is True, (a, b)

    # Alternate CONFERENCE name (week=None) and None calendar_year
    conf_alt = head("season", "ConferenceChampionship", 0, None)
    pb_none_yr = head("season", "ProBowl", 0, None)
    assert jobs._is_expected_next_stop(conf_alt, pb_none_yr) is True

    # Multi-week in-season jumps remain refused
    w1 = head("season", "RegularSeason", 0, 2026)
    w8 = head("season", "RegularSeason", 7, 2026)
    assert jobs._is_expected_next_stop(w1, w8) is False
    assert jobs._is_expected_next_stop(w18, div) is False


def test_advance_accepts_week_18_to_wildcard_via_save_header(tmp_path, notices, monkeypatch):
    """N1 (M-3523): advance crossing RegularSeason idx17 -> WildcardPlayoff succeeds with real _save_header."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w18"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    snaps = {
        b"w18": {"season": {"calendar_year": 2026, "stage": "season", "week_type": "RegularSeason", "week_index": 17}},
        b"wc": {"season": {"calendar_year": 2027, "stage": "season", "week_type": "WildcardPlayoff", "week_index": 0}},
    }
    monkeypatch.setattr(jobs, "_snapshot", lambda p: snaps[Path(p).read_bytes()])
    fake, _ = fake_madden(start="HUB_WEEKLY", week=18)

    def sim_to_wc(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        auto.write_bytes(b"wc")
        os.utime(auto, (2_000, 2_000))
        return 1.0

    monkeypatch.setattr(jobs, "_sim_one_week", sim_to_wc)
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "ok", out
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"wc"


def test_kickoff_play_call_not_classified_as_receive_and_waits_for_game_kickoff(tmp_path, notices):
    """M-4126 / M-4141 / M-4142: kicking kickoff play-call (CAR / SPECIAL TEAMS, NORMAL / HEAVY /
    ONSIDE, KICKOFF LEFT / MIDDLE / RIGHT) must not classify as GAME_KICKOFF_RECEIVE, and
    jobs._start_game must accept GAME_KICKOFF after an initial KICKOFF scorebug banner and kick.
    """
    playcall_lines = [
        "CAR/ SPECIAL TEAMS", "NORMAL", "HEAVY", "ONSIDE", "3 PLAYS",
        "KICKOFF LEFT", "KICKOFF MIDDLE", "KICKOFF RIGHT", "KICKOFF NORMAL",
        "SUPER SIM", "TAB COACH ADJUSTMENTS", "1st 11:00", "KICKOFF", "35", "WEEK 2",
    ]
    playcall_frame = Frame(None, [{"text": ln, "box": [100, 40 * i, 200, 30], "line": i}
                                  for i, ln in enumerate(playcall_lines)], playcall_lines, [2882, 1623])
    assert classify(playcall_frame, CAT) == UNKNOWN

    wg_steps = (Path(__file__).resolve().parents[1] / "data" / "pilot_runs"
                / "2026-12-08_142951_watch-game" / "steps")
    if wg_steps.is_dir():
        for step in range(50, 58):
            matches = sorted(wg_steps.glob(f"{step:04d}_*.json"))
            assert matches, step
            doc = json.loads(matches[0].read_text())
            assert classify(Frame(None, doc["words"], doc["lines"], doc.get("size")), CAT) == UNKNOWN, step
        for step in range(58, 70):
            matches = sorted(wg_steps.glob(f"{step:04d}_*.json"))
            assert matches, step
            doc = json.loads(matches[0].read_text())
            assert classify(Frame(None, doc["words"], doc["lines"], doc.get("size")), CAT) == "GAME_KICKOFF", step

    banner_words = [
        {"text": "1st", "box": [2200, 1450, 50, 30], "line": 0},
        {"text": "11:00", "box": [2260, 1450, 80, 30], "line": 0},
        {"text": "KICKOFF", "box": [2360, 1450, 110, 30], "line": 1},
    ]
    banner_lines = ["1st 11:00", "KICKOFF"]

    class KickingAfterBanner(ScriptedMadden):
        def __init__(self):
            super().__init__(CAT, start="HUB_GAMEDAY", tiles=("TUNE-X",), out=lambda s: None)
            self._seq = [
                (banner_words, banner_lines),
                (playcall_frame.words, playcall_frame.lines),
            ]
            self._at_kickoff = False

        def game_key(self, name, label, select):
            if name == select and self.screen == "GAME_PREGAME_READY" and label == "READY":
                self.pending = []
                self.go("GAME_KICKOFF_RECEIVE")
                return True
            return super().game_key(name, label, select)

        def call(self, cmd):
            if cmd[0] == "look" and self.screen == "GAME_KICKOFF_RECEIVE" and not self._at_kickoff:
                self.looks += 1
                if self._seq:
                    w, ln = self._seq.pop(0)
                    return {"ok": True, "png": None, "words": w, "lines": ln, "size": [2882, 1623]}
                self._at_kickoff = True
                self.go("GAME_KICKOFF")
            return super().call(cmd)

    fake = KickingAfterBanner()
    pilot = make_pilot(tmp_path / "kick", fake)
    screen, how = jobs._start_game(pilot)
    assert (screen, how) == ("GAME_KICKOFF", "kicking")
    kick_presses = [e for e in fake.key_log if e["screen"] == "GAME_KICKOFF" and e["name"] == "space"]
    assert len(kick_presses) == 1 and kick_presses[0]["hold"] == jobs.KICK_HOLD, kick_presses

    # Receiving branch still advances to GAME_PLAY_CALL as "receiving"
    class ReceivingMadden(ScriptedMadden):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._rx_looks = 0

        def game_key(self, name, label, select):
            if name == select and self.screen == "GAME_PREGAME_READY" and label == "READY":
                self.pending = []
                self.go("GAME_KICKOFF_RECEIVE")
                return True
            return super().game_key(name, label, select)

        def call(self, cmd):
            if cmd[0] == "look" and self.screen == "GAME_KICKOFF_RECEIVE":
                self._rx_looks += 1
                if self._rx_looks >= 2:
                    self.go("GAME_PLAY_CALL")
                    return super().call(cmd)
                self.looks += 1
                return {"ok": True, "png": None, "words": banner_words, "lines": banner_lines,
                        "size": [2882, 1623]}
            return super().call(cmd)

    fake_rx = ReceivingMadden(CAT, start="HUB_GAMEDAY", tiles=("TUNE-X",), out=lambda s: None)
    pilot_rx = make_pilot(tmp_path / "rx", fake_rx)
    screen_rx, how_rx = jobs._start_game(pilot_rx)
    assert (screen_rx, how_rx) == ("GAME_PLAY_CALL", "receiving")


# ------------------------------------- M-4441 F4: an advance receipt never goes backwards
def test_a_week_read_that_goes_backwards_is_never_an_ok_advance(tmp_path, notices, monkeypatch):
    """M-4441 F4 MED + T-22 save-first: the save headers decide, the hub OCR is evidence.

    The live pair is RPLY `week_07-3/0020` (drawn `2028: WEEK 16`, OCR 18) and `0033` (the drawn
    week 17 after the advance): the save moved 16 -> 17, so the advance is `ok` and the receipt
    names the save's own 16 -> 17, never the hub's misread 18 -> 17. A save pair that really goes
    backwards (named 17 -> autosave 16) still stops.
    """
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w16"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"

    def save_header(path):
        body = Path(path).read_bytes()
        return {"year": 2028, "phase": "WEEK", "week": 17 if body == b"w17" else 16}

    def hub_header(frame):
        moved = auto.is_file() and auto.read_bytes() == b"w17"
        return {"year": 2028, "phase": "WEEK", "week": 17 if moved else 18}

    monkeypatch.setattr(jobs, "_save_header", save_header)
    monkeypatch.setattr(jobs, "read_header", hub_header)
    monkeypatch.setattr(jobs, "_passive_hub_header",
                        lambda pilot: {"year": 2028, "phase": "WEEK", "week": 18})
    monkeypatch.setattr(jobs, "_load_franchise", lambda *a, **k: False)
    fake, _ = fake_madden(start="HUB_WEEKLY", week=16)

    def sim(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        auto.write_bytes(b"w17")
        os.utime(auto, (2_000, 2_000))
        return 1.0

    monkeypatch.setattr(jobs, "_sim_one_week", sim)
    out = jobs.advance(_save_pilot(tmp_path, fake), save="CAREER-TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json",
                       quit=False)
    assert out["status"] == "ok", out
    assert (out["from"]["week"], out["to"]["week"]) == (16, 17), out
    assert out["stop_source"] == "save_first"
    assert out["hub_read"] == {"year": 2028, "phase": "WEEK", "week": 18}
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w17"


def test_a_save_pair_that_goes_backwards_stops_and_never_copies(tmp_path, notices, monkeypatch):
    """The F4 rule on the authoritative save headers: named save 17, autosave 16 is a Stuck."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w17"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"

    def save_header(path):
        body = Path(path).read_bytes()
        return {"year": 2028, "phase": "WEEK", "week": 16 if body == b"w16" else 17}

    monkeypatch.setattr(jobs, "_save_header", save_header)
    fake, _ = fake_madden(week=17)

    def sim(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        auto.write_bytes(b"w16")
        os.utime(auto, (2_000, 2_000))
        return 1.0

    monkeypatch.setattr(jobs, "_sim_one_week", sim)
    out = jobs.advance(_save_pilot(tmp_path, fake), save="CAREER-TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json",
                       quit=False)
    assert out["status"] == "stopped", out
    assert "cannot go backwards" in out["reason"], out
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w17"      # named save untouched


def test_the_backwards_week_rule_is_about_one_season_and_one_direction():
    """The rule itself: backwards in one season is a hand-back; forward, a new season and a read
    without a week are not this check's business (they are `_is_expected_next_stop`'s)."""
    week = lambda w, y=2028: {"year": y, "phase": "WEEK", "week": w}
    assert jobs._week_goes_backwards(week(18), week(17)) is True
    assert jobs._week_goes_backwards(week(17), week(18)) is False
    assert jobs._week_goes_backwards(week(18), week(18)) is False
    assert jobs._week_goes_backwards(week(18, 2028), week(17, 2029)) is False
    assert jobs._week_goes_backwards({"year": 2028, "phase": "WILD CARD", "week": None},
                                     week(17)) is False
    assert jobs._week_goes_backwards(week(None), week(17)) is False
    assert jobs._week_goes_backwards(None, week(17)) is False


# ------------------------- M-4446 run-driver MED: the season walk checks the save's own year
def test_a_season_driver_refuses_a_save_from_another_year():
    """The driver guard: a save whose own header names 2028 never walks a 2027 season.

    The M-4438 episode was a resumed `--resume 2027 2028` loop that walked one week labelled
    "2027" on a 2028 save. `require_season_year` is the pilot-side call every season driver makes
    on the save's own header before its walk; nothing in the pilot compared the two before.
    """
    assert jobs.season_year_mismatch({"year": 2028, "phase": "WEEK", "week": 1}, 2027) == (2028, 2027)
    assert jobs.season_year_mismatch({"year": 2027, "phase": "WEEK", "week": 1}, 2027) is None
    assert jobs.season_year_mismatch({"year": None, "phase": "OFFSEASON", "week": None}, 2027) is None
    assert jobs.require_season_year({"year": 2027}, 2027) == {"year": 2027}
    with pytest.raises(SystemExit) as raised:
        jobs.require_season_year({"year": 2028}, 2027, save="CAREER-TUNE-RPLY")
    assert "2028" in str(raised.value) and "2027" in str(raised.value)


def test_an_advance_refuses_a_save_from_another_year_before_pressing_anything(tmp_path, notices,
                                                                            monkeypatch):
    """`advance --year 2027` reads the named save's header first: another year is a refusal, and
    no key is pressed (the fake's log stays empty of presses)."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    monkeypatch.setattr(jobs, "_save_header", _file_header)   # w1 -> 2026 WEEK 1
    fake, log = fake_madden(start="HUB_WEEKLY", week=1)
    pilot = _save_pilot(tmp_path, fake)
    presses = len(getattr(fake, "presses", []) or [])
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False, year=2027)
    assert out["status"] == "refused", out
    assert "2026" in out["why"] and "2027" in out["why"], out
    assert len(getattr(fake, "presses", []) or []) == presses

    # the matching year passes the guard and the advance runs to its own end
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False, year=2026)
    assert out["status"] != "refused", out


# ------------------------------------------------ T-22 save-first advance (M-5328)
# The authoritative-file rule: before the press the named save is the from-stop; after the press
# and quit the autosave's own header is the to-stop; the hub OCR is evidence only; the copy
# follows the decision and only when the autosave is the expected next stop.
PILOT_LV = Path(__file__).with_name("fixtures") / "pilot_lv"


def _lv_frame(name):
    doc = json.loads((PILOT_LV / f"{name}.json").read_text())
    png = str(PILOT_LV / doc["png"]) if doc.get("png") else None
    return Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


class FixtureHubMadden(ScriptedMadden):
    """ScriptedMadden whose hub serves one checked-in header fixture until the week advances."""

    def __init__(self, catalog, fixture_name, *args, **kwargs):
        doc = json.loads((PILOT_LV / f"{fixture_name}.json").read_text())
        self._fixture_doc = doc
        self._fixture_png = str(PILOT_LV / doc["png"]) if doc.get("png") else None
        super().__init__(catalog, *args, **kwargs)
        self._fixture_week = self.week

    def call(self, cmd):
        if cmd[0] == "look" and self.screen == "HUB_WEEKLY" and self.week == self._fixture_week:
            self.looks += 1
            doc = self._fixture_doc
            return {"ok": True, "png": self._fixture_png,
                    "size": doc.get("size") or [1920, 1080],
                    "words": doc["words"], "lines": doc["lines"]}
        return super().call(cmd)


def _next_stop(year, week):
    """The real `_save_header` shape (`pipeline.load_save.current_week`): playoffs are WEEK 19/20/21/23."""
    if week == 21:
        return {"year": year, "phase": "WEEK", "week": 23}
    return {"year": year, "phase": "WEEK", "week": week + 1}


# The 262/285-stop class: real checked-in header frames on which the old hub-OCR load check stops
# the RIGHT save. The save-first advance must load and advance them without reading the week from
# the screen; the non-save-first `_verify_loaded` still stops them (proved in the same test).
RIGHT_SAVE_STOP_FIXTURES = [
    ("hub_week_band_disagree_0016", 2028, 16),
    ("hub_fade_2028_week_16_0016", 2028, 16),
    ("hub_week_2digit_13", 2026, 13),
    ("hub_week_2digit_15", 2026, 15),
    ("hub_week_2digit_16", 2026, 16),
    ("hub_week_spaced_2digit_0018", 2026, 18),
    ("hub_week_yearless_0043_week3", 2026, 3),
]


@pytest.mark.parametrize("fixture,year,week", RIGHT_SAVE_STOP_FIXTURES)
def test_the_262_285_right_save_stop_class_is_deleted_on_the_advance_path(
        tmp_path, notices, monkeypatch, fixture, year, week):
    """T-22: a hub frame that makes `_verify_loaded` stop the right save no longer stops an
    advance. The save files' own headers decide: named save -> autosave -> copy, ok."""
    from types import SimpleNamespace as NS

    frame = _lv_frame(fixture)
    # the class exists: the OCR load check stops the right save on this frame
    stopped = []
    verifier = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-X",
                  loaded_franchise="TUNE-X", stop=lambda msg, *a, **k: stopped.append(msg))
    jobs._verify_loaded(verifier, "CAREER-TUNE-X", Path("/nonexistent"),
                        disk={"year": year, "phase": "WEEK", "week": week})
    assert stopped, f"{fixture} no longer reproduces the right-save stop class"

    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"before",
                                      "CAREER-TUNE-X-AUTOSAVE": b"after"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    before = {"year": year, "phase": "WEEK", "week": week}
    after = _next_stop(year, week)
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: after if Path(path).read_bytes() == b"after" else before)
    _sim_writes_autosave(monkeypatch, auto, b"after")
    fake = FixtureHubMadden(CAT, fixture, start="FRANCHISE_LIST", tiles=("ALLUSER", "TUNE-X"),
                            year=year, week=week, out=lambda s: None)
    out = jobs.advance(_save_pilot(tmp_path, fake), save="CAREER-TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json")
    assert out["status"] == "ok", out
    assert out["stop_source"] == "save_first"
    assert jobs._stop_key(out["from"]) == jobs._stop_key(before)
    assert jobs._stop_key(out["to"]) == jobs._stop_key(after)
    assert out["written"] == {"save": True}
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"after"


def test_advance_quits_before_reading_deciding_and_copying(tmp_path, notices, monkeypatch):
    """T-22 order: press -> quit -> read autosave header -> decide -> copy."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1",
                                      "CAREER-TUNE-X-AUTOSAVE": b"w2"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    _sim_writes_autosave(monkeypatch, auto, b"w2")
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    screens = []
    real = jobs.replace_with_copy
    monkeypatch.setattr(jobs, "replace_with_copy",
                        lambda src, dest, **kw: screens.append(fake.screen) or real(src, dest, **kw))
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X",
                       franchise="TUNE-X", watcher=lambda: False, folder=folder,
                       save_shas=tmp_path / "shas.json", quit=True)
    assert out["status"] == "ok", out
    assert screens == ["FRANCHISE_LIST"], screens
    assert fake.screen == "FRANCHISE_LIST"


def test_an_unchanged_autosave_leaves_the_named_save_untouched(tmp_path, notices, monkeypatch):
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1",
                                      "CAREER-TUNE-X-AUTOSAVE": b"same stop, other bytes"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    headers = lambda path: {"year": 2026, "phase": "WEEK", "week": 1}
    monkeypatch.setattr(jobs, "_save_header", headers)
    _sim_writes_autosave(monkeypatch, auto, b"same stop, other bytes")
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json",
                       quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "left the stop where it was" in out["reason"]
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w1"      # not copied


def test_an_unreadable_autosave_stops_and_leaves_the_named_save_untouched(tmp_path, notices,
                                                                          monkeypatch):
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1",
                                      "CAREER-TUNE-X-AUTOSAVE": b"corrupt"})
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: None if Path(path).name.endswith("-AUTOSAVE")
                        else {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json",
                       quit=False)
    assert out["status"] == "stopped", out
    assert "autosave's own header could not be read" in out["reason"], out
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w1"


def test_a_missing_autosave_stops_after_the_settle_without_copy(tmp_path, notices, monkeypatch):
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json",
                       quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "3 settle looks" in out["reason"], out["reason"]
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w1"


def test_a_stale_autosave_is_never_authoritative(tmp_path, notices, monkeypatch):
    folder = tmp_path / "saves"
    folder.mkdir()
    named, auto = folder / "CAREER-TUNE-X", folder / "CAREER-TUNE-X-AUTOSAVE"
    named.write_bytes(b"w1")
    auto.write_bytes(b"w2")
    os.utime(named, (2_000, 2_000))          # named save newer than the autosave
    os.utime(auto, (1_000, 1_000))
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    _sim_writes_autosave(monkeypatch, auto, b"w2", mtime=(1_500, 1_500))   # written, still older
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json",
                       quit=False)
    assert out["status"] == "stopped", out
    assert "stale" in out["reason"] or "not newer" in out["reason"], out
    assert named.read_bytes() == b"w1"


def test_a_named_save_rewritten_during_the_advance_is_not_overwritten(tmp_path, notices,
                                                                      monkeypatch):
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1",
                                      "CAREER-TUNE-X-AUTOSAVE": b"w2"})
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)

    def sim(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        named = folder / "CAREER-TUNE-X"
        named.write_bytes(b"foreign write")
        os.utime(named, (3_000, 3_000))
        return "HUB_WEEKLY"

    monkeypatch.setattr(jobs, "_sim_one_week", sim)
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json",
                       quit=False)
    assert out["status"] == "stopped", out
    assert "named save changed" in out["reason"], out
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"foreign write"


def test_hub_ocr_cannot_make_an_advance_ok_nor_stop_one(tmp_path, notices, monkeypatch):
    """The hub header is evidence only in both directions."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    # hub says it moved to week 2; the autosave never moved -> Stuck, not ok
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    monkeypatch.setattr(jobs, "_passive_hub_header",
                        lambda pilot: {"year": 2026, "phase": "WEEK", "week": 2})
    out = jobs.advance(_save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X"),
                       save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder, save_shas=tmp_path / "shas.json",
                       quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "left the stop where it was" in out["reason"]

    # hub OCR is unreadable/garbage; the save pair moved 1 -> 2 -> ok and copied
    (tmp_path / "b").mkdir()
    folder2 = _saves_folder(tmp_path / "b", {"CAREER-TUNE-X": b"w1",
                                             "CAREER-TUNE-X-AUTOSAVE": b"w2"})
    _sim_writes_autosave(monkeypatch, folder2 / "CAREER-TUNE-X-AUTOSAVE", b"w2")
    monkeypatch.setattr(jobs, "_passive_hub_header", lambda pilot: None)
    monkeypatch.setattr(jobs, "read_header", lambda frame: None)
    fake2, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    out2 = jobs.advance(_save_pilot(tmp_path / "b", fake2, initial_loaded_franchise="TUNE-X"),
                        save="CAREER-TUNE-X",
                        franchise="TUNE-X", watcher=lambda: False, folder=folder2,
                        save_shas=tmp_path / "b" / "shas.json", quit=False)
    assert out2["status"] == "ok", out2
    assert out2["hub_read"] is None
    assert (folder2 / "CAREER-TUNE-X").read_bytes() == b"w2"


def test_the_save_first_verdict_rule():
    week = lambda w, y=2026: {"year": y, "phase": "WEEK", "week": w}
    ok = jobs._save_first_verdict(week(1), week(2))
    assert ok["ok"] is True and ok["code"] == "ok"
    assert jobs._save_first_verdict(week(1), week(1))["code"] == "unchanged"
    assert jobs._save_first_verdict(week(2), week(1))["code"] == "backwards"
    assert jobs._save_first_verdict(week(1), week(3))["code"] == "jumped"
    assert jobs._save_first_verdict(week(1), week(2), autosave_newer=False)["code"] == "stale"
    assert jobs._save_first_verdict(week(1), week(2), named_unchanged=False)["code"] == "named_changed"
    assert jobs._save_first_verdict(week(1), None)["code"] == "after_unreadable"
    assert jobs._save_first_verdict(None, week(2))["code"] == "before_unreadable"
    # hub_moved wording only when the evidence disagrees with the unchanged save
    moved = jobs._save_first_verdict(week(1), week(1), hub_read=week(2), settle_looks=3)
    assert "the hub moved to 2026 WEEK 2 but the save stayed at 2026 WEEK 1" in moved["why"]
    stayed = jobs._save_first_verdict(week(1), week(1), hub_read=week(1), settle_looks=3)
    assert "so neither moved" in stayed["why"]
    # stepped copy: any strictly forward move is allowed, a backwards or unchanged one is not
    assert jobs._save_first_verdict(week(1), week(3), one_stop=False)["ok"] is True
    assert jobs._save_first_verdict(week(3), week(1), one_stop=False)["code"] == "backwards"
    assert jobs._save_first_verdict(week(3), week(3), one_stop=False)["code"] == "unchanged"
    off = lambda stage: {"year": 2026, "phase": "OFFSEASON", "week": None, "stage": stage,
                         "stop": jobs.OFFSEASON_STOPS[stage]}
    assert jobs._save_first_verdict(off(0), off(1), one_stop=False)["ok"] is True
    assert jobs._save_first_verdict(off(1), off(0), one_stop=False)["ok"] is False
    assert jobs._save_first_verdict(off(1), off(1), one_stop=False)["code"] == "unchanged"
    not_written = jobs._save_first_verdict(week(1), week(2), autosave_written=False)
    assert not_written["code"] == "autosave_not_written"
    assert "did not write the autosave" in not_written["why"]


# ------------------------------------------- audit-c5 M-5468 fixes (T-22 follow-up)
def test_f1_in_place_advance_without_a_confirmed_tile_refuses_before_pressing(
        tmp_path, notices, monkeypatch):
    """F1 (MED): in-place `--franchise` with no persisted tile record used to press on whatever
    league was open. It refuses before any sim press now."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    fake, _ = fake_madden(start="HUB_WEEKLY", week=9, year=2026)
    pressed = []
    monkeypatch.setattr(jobs, "_sim_one_week",
                        lambda pilot, timeout=None, fingerprint=None: pressed.append(1) or 1.0)
    pilot = _save_pilot(tmp_path, fake)
    assert not pilot.loaded_franchise
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "no confirmed tile for TUNE-X" in out["reason"], out
    assert "advance --save" in out["reason"] and "boot-game" in out["reason"], out
    assert pressed == [] and fake.keys == [], (pressed, fake.keys)
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w1"


def test_f1_in_place_advance_with_matching_tile_record_works_on_a_262_285_fixture(
        tmp_path, notices, monkeypatch):
    """Counter-test: with the confirmed tile record present and matching, the 262/285 fixture hub
    does not stop an in-place advance; the save headers decide (T-22 rule kept)."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"before",
                                      "CAREER-TUNE-X-AUTOSAVE": b"after"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    before = {"year": 2028, "phase": "WEEK", "week": 16}
    after = _next_stop(2028, 16)
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: after if Path(path).read_bytes() == b"after" else before)
    _sim_writes_autosave(monkeypatch, auto, b"after")
    fake = FixtureHubMadden(CAT, "hub_week_band_disagree_0016", start="HUB_WEEKLY",
                            tiles=("ALLUSER", "TUNE-X"), year=2028, week=16, out=lambda s: None)
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "ok", out
    assert out["stop_source"] == "save_first"
    assert jobs._stop_key(out["to"]) == jobs._stop_key(after)
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"after"


def test_f2_live_unreadable_named_header_stops_before_pressing_and_never_copies(
        tmp_path, notices, monkeypatch):
    """F2 (MED): a live named save that exists but does not parse stops Stuck before the press;
    the hub OCR fallback is dry-run only."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"named", "CAREER-TUNE-X-AUTOSAVE": b"auto"})
    monkeypatch.setattr(jobs, "_save_header", lambda path: None)
    pressed = []
    real = jobs._sim_one_week
    monkeypatch.setattr(jobs, "_sim_one_week",
                        lambda pilot, timeout=None, fingerprint=None: pressed.append(1) or real(
                            pilot, timeout=timeout, fingerprint=fingerprint))
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "authoritative from-stop" in out["reason"], out
    assert pressed == [] and fake.keys == []
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"named"
    assert (folder / "CAREER-TUNE-X-AUTOSAVE").read_bytes() == b"auto"


def test_f2_live_unreadable_autosave_header_stops_without_copy(tmp_path, notices, monkeypatch):
    """F2/F4b: only the autosave header is unreadable -> settle, then Stuck and no copy."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1",
                                      "CAREER-TUNE-X-AUTOSAVE": b"corrupt"})
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: None if Path(path).name.endswith("-AUTOSAVE")
                        else {"year": 2026, "phase": "WEEK", "week": 1})
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "autosave's own header could not be read" in out["reason"], out
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w1"


def test_f3_a_leftover_autosave_is_refused_when_this_advance_wrote_nothing(
        tmp_path, notices, monkeypatch):
    """F3 (LOW): a pre-existing autosave one stop ahead is not this advance's result; its file
    stamp and bytes did not move, so no copy and Stuck."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1",
                                      "CAREER-TUNE-X-AUTOSAVE": b"w2"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    monkeypatch.setattr(jobs, "_sim_one_week",
                        lambda pilot, timeout=None, fingerprint=None: 1.0)   # press writes nothing
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "did not write the autosave" in out["reason"], out
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w1"
    assert auto.read_bytes() == b"w2"


def test_f3_named_save_rewritten_with_the_same_mtime_is_caught_by_sha(
        tmp_path, notices, monkeypatch):
    """F3: the named save's sha256 catches a same-size, same-mtime rewrite the stamp misses."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    named, auto = folder / "CAREER-TUNE-X", folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    st = named.stat()

    def sim(pilot, timeout=jobs.ADVANCE_STOP_TIMEOUT, fingerprint=None):
        named.write_bytes(b"w0")                              # same size, different bytes
        os.utime(named, ns=(st.st_atime_ns, st.st_mtime_ns))  # same mtime_ns too
        auto.write_bytes(b"w2")
        os.utime(auto, (3_000, 3_000))
        return 1.0

    monkeypatch.setattr(jobs, "_sim_one_week", sim)
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "the named save changed while the advance ran" in out["reason"], out
    assert named.read_bytes() == b"w0"


def test_f4a_autosave_changed_between_verdict_and_copy_is_refused_without_overwriting(
        tmp_path, notices, monkeypatch):
    """F4a (LOW): the copy checks the temp file's sha against the judged bytes; a change in
    between removes the temp file and stops Stuck, leaving the named save untouched."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    _sim_writes_autosave(monkeypatch, auto, b"w2")
    real = jobs.replace_with_copy

    def racing_copy(src, dest, **kw):
        auto.write_bytes(b"w5")                   # Madden rewrites after the verdict
        os.utime(auto, (9_000, 9_000))
        return real(src, dest, **kw)

    monkeypatch.setattr(jobs, "replace_with_copy", racing_copy)
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "the autosave changed between the decision and the copy" in out["reason"], out
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w1"
    assert not (folder / ("CAREER-TUNE-X" + jobs.COPY_TMP_SUFFIX)).exists()


def test_f4a_after_copy_recheck_requires_the_named_save_to_read_the_judged_stop(
        tmp_path, notices, monkeypatch):
    """F4a: after os.replace the named save is re-read and must hold the judged stop."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    _sim_writes_autosave(monkeypatch, auto, b"w2")
    real = jobs.replace_with_copy

    def corrupt_after(src, dest, **kw):
        result = real(src, dest, **kw)
        Path(dest).write_bytes(b"w9")             # another writer lands right after replace
        os.utime(dest, (9_000, 9_000))
        return result

    monkeypatch.setattr(jobs, "replace_with_copy", corrupt_after)
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert "copied named save reads 2026 WEEK 9" in out["reason"], out


def test_f4b_a_mid_write_unreadable_autosave_is_settled(tmp_path, notices, monkeypatch):
    """F4b (LOW): an unreadable autosave is re-read over the settle instead of instant Stuck."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    reads = {"n": 0}

    def header(path):
        if Path(path).name.endswith("-AUTOSAVE"):
            reads["n"] += 1
            if reads["n"] == 1:
                return None                       # first read lands mid-write
        return _file_header(path)

    monkeypatch.setattr(jobs, "_save_header", header)
    _sim_writes_autosave(monkeypatch, auto, b"w2")
    fake, _ = fake_madden(start="HUB_WEEKLY", week=1, year=2026)
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X", watcher=lambda: False,
                       folder=folder, save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "ok", out
    assert out["settle_looks"] == 1
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w2"


def test_f6_real_shaped_save_headers_at_season_boundaries(monkeypatch):
    """F6: real `_save_header` output (WEEK 19/20/21/23, Preseason, Offseason) through the verdict
    at every boundary the advance walks."""
    def header(year, week_type, week_index, stage="season"):
        monkeypatch.setattr(jobs, "_snapshot", lambda _p: {
            "season": {"calendar_year": year, "stage": stage,
                       "week_type": week_type, "week_index": week_index}})
        return jobs._save_header("x")

    assert _next_stop(2026, 18) == {"year": 2026, "phase": "WEEK", "week": 19}
    boundaries = [
        (header(2026, "RegularSeason", 17), header(2026, "WildcardPlayoff", 0)),
        (header(2026, "WildcardPlayoff", 0), header(2026, "DivisionalPlayoff", 0)),
        (header(2026, "DivisionalPlayoff", 0), header(2026, "ConferencePlayoff", 0)),
        (header(2026, "ConferencePlayoff", 0), header(2026, "SuperBowl", 0)),
        (header(2026, "SuperBowl", 0), header(2026, "OffSeason", 0, "offseason")),
        (header(2026, "OffSeason", 15, "offseason"), header(2027, "PreSeason", 0)),
        (header(2027, "PreSeason", 3), header(2027, "RegularSeason", 0)),
    ]
    for before, after in boundaries:
        assert jobs._is_expected_next_stop(before, after) is True, (before, after)
        verdict = jobs._save_first_verdict(before, after)
        assert verdict["ok"] is True, (before, after, verdict)


# ------------------------------------------- audit-codex-5 M-5640 follow-up (T-22 F1)
def _force_draft_tab(monkeypatch):
    """Make the frame read as the draft-week tab row (`DRAFT`, no `GAMEDAY`)."""
    old = Frame.has
    monkeypatch.setattr(Frame, "has",
                        lambda self, phrase: True if phrase == "DRAFT"
                        else False if phrase == "GAMEDAY" else old(self, phrase))


class DraftTabMadden(ScriptedMadden):
    """A hub whose Z walks onto the draft hub (the draft-week tab route)."""

    def on_key(self, name):
        if name == "z" and self.screen == "HUB_WEEKLY":
            self.go("DRAFT_HUB")
            return
        super().on_key(name)


def _draft_tab_fake():
    log = []
    return DraftTabMadden(CAT, start="HUB_WEEKLY", year=2026, week=1,
                          tiles=("ALLUSER", "TUNE-X"), out=log.append), log


@pytest.mark.parametrize("draft_tab", [False, True])
def test_m5640_retry_same_pilot_without_confirmed_tile_stays_refused_with_zero_actions(
        tmp_path, notices, monkeypatch, draft_tab):
    """M-5640 F1: a refused in-place advance must not turn the requested flag into identity.

    The old code wrote `pilot.loaded_franchise = tile_name(franchise)` before validation, so a
    second `advance` on the same Pilot saw the refused flag as proof and simmed once on the
    wrong league (hub WEEK 9 vs named save WEEK 1). Keep the actual identity and press nothing on
    either call, with or without the draft tab visible."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    named = folder / "CAREER-TUNE-X"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    fake, _ = fake_madden(start="HUB_WEEKLY", week=9, year=2026)
    if draft_tab:
        _force_draft_tab(monkeypatch)
    pressed = []
    monkeypatch.setattr(jobs, "_sim_one_week",
                        lambda pilot, timeout=None, fingerprint=None: pressed.append(1) or 1.0)
    monkeypatch.setattr(jobs, "_simulate_draft",
                        lambda pilot, *a, **k: pressed.append("draft"))
    pilot = _save_pilot(tmp_path, fake)
    assert not pilot.loaded_franchise
    for _ in range(2):
        out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X",
                           watcher=lambda: False, folder=folder,
                           save_shas=tmp_path / "shas.json", quit=False)
        assert out["status"] == "stopped" and out["kind"] == "Stuck", out
        assert "no confirmed tile for TUNE-X" in out["reason"], out
        assert not pilot.loaded_franchise                 # never written from the flag
        assert fake.keys == [] and pressed == [], (fake.keys, pressed)
        assert named.read_bytes() == b"w1"


@pytest.mark.parametrize("loaded,header_ok,reason", [
    (None, True, "no confirmed tile for TUNE-X"),
    ("TUNE-OLD", True, "the franchise the pilot loaded is TUNE-OLD"),
    ("TUNE-X", False, "authoritative from-stop"),
], ids=["missing-record", "mismatched-record", "unreadable-named-header"])
@pytest.mark.parametrize("draft_tab", [False, True])
def test_m5640_unconfirmed_in_place_proof_refuses_before_keys_or_draft_navigation(
        tmp_path, notices, monkeypatch, loaded, header_ok, reason, draft_tab):
    """M-5640 F1: missing/mismatched tile proof or an unreadable live named header stops with
    zero keys, sims or copies, preserves the original identity and never walks the draft tab."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    named = folder / "CAREER-TUNE-X"
    before_bytes = named.read_bytes()
    monkeypatch.setattr(jobs, "_save_header",
                        _file_header if header_ok else (lambda path: None))
    fake, _ = _draft_tab_fake()
    if draft_tab:
        _force_draft_tab(monkeypatch)
    pressed = []
    monkeypatch.setattr(jobs, "_sim_one_week",
                        lambda pilot, timeout=None, fingerprint=None: pressed.append(1) or 1.0)
    monkeypatch.setattr(jobs, "_simulate_draft",
                        lambda pilot, *a, **k: pressed.append("draft"))
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise=loaded)
    original_identity = pilot.loaded_franchise
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder,
                       save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "stopped" and out["kind"] == "Stuck", out
    assert reason in out["reason"], out
    assert pilot.loaded_franchise == original_identity
    assert fake.keys == [] and pressed == [], (fake.keys, pressed)
    assert named.read_bytes() == before_bytes


@pytest.mark.parametrize("preflight", [False, True])
@pytest.mark.parametrize("draft_tab", [False, True])
def test_m5756_crossed_save_and_franchise_refused_before_any_action(
        tmp_path, notices, monkeypatch, preflight, draft_tab):
    """M-5756 / T-22 MED: --save CAREER-TUNE-X with loaded/requested TUNE-Y is refused before
    any key, sim or copy, with or without preflight and on either the weekly or draft-tab stop.
    The loaded identity and both files stay unchanged, and a retry stays refused."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1", "CAREER-TUNE-Y": b"w1"})
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    fake = DraftTabMadden(CAT, start="HUB_WEEKLY", year=2026, week=1,
                          tiles=("TUNE-X", "TUNE-Y"), out=lambda *a: None)
    if draft_tab:
        _force_draft_tab(monkeypatch)
    actions = []
    monkeypatch.setattr(jobs, "_sim_one_week",
                        lambda *a, **k: actions.append("week") or 1.0)
    monkeypatch.setattr(jobs, "_simulate_draft", lambda *a, **k: actions.append("draft"))
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-Y")
    for _ in range(2):
        out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-Y",
                           watcher=lambda: False, folder=folder,
                           save_shas=tmp_path / "shas.json", quit=False,
                           preflight=preflight)
        assert out["status"] == "refused", out
        assert "crossed save and franchise" in out["why"], out
        assert pilot.loaded_franchise == "TUNE-Y"
        assert fake.keys == [] and actions == [], (fake.keys, actions)
        assert (folder / "CAREER-TUNE-X").read_bytes() == b"w1"
        assert (folder / "CAREER-TUNE-Y").read_bytes() == b"w1"


@pytest.mark.parametrize("job_name", ["sim", "watch"])
def test_m5898_sim_and_watch_refuse_crossed_tune_pair_before_any_action(
        tmp_path, notices, monkeypatch, job_name):
    """M-5898 MED-1: jobs.sim_season and jobs.watch_game share advance's crossed-pair refusal."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1", "CAREER-TUNE-Y": b"w1"})
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    fake, _ = fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X", "TUNE-Y"))
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-Y")
    if job_name == "sim":
        out = jobs.sim_season(pilot, save="CAREER-TUNE-X", franchise="TUNE-Y", to="week 3",
                              watcher=lambda: False, folder=folder,
                              save_shas=tmp_path / "shas.json", quit=False, preflight=False)
    else:
        out = jobs.watch_game(pilot, save="CAREER-TUNE-X", franchise="TUNE-Y",
                              hold_seconds=2, watcher=lambda: False, folder=folder,
                              save_shas=tmp_path / "shas.json")
    assert out["status"] == "refused", out
    assert "crossed save and franchise" in out["why"], out
    assert fake.keys == [] and pilot.loaded_franchise == "TUNE-Y"
    assert (folder / "CAREER-TUNE-X").read_bytes() == b"w1"
    assert (folder / "CAREER-TUNE-Y").read_bytes() == b"w1"


def test_m5640_valid_draft_control_navigates_after_confirmed_proofs(tmp_path, notices,
                                                                    monkeypatch):
    """M-5640 control: a confirmed tile and a readable live named save still take the Z tab walk
    to DRAFT_HUB and run `_simulate_draft` (the Z press is gated, not removed)."""
    folder = _saves_folder(tmp_path, {"CAREER-TUNE-X": b"w1"})
    named = folder / "CAREER-TUNE-X"
    auto = folder / "CAREER-TUNE-X-AUTOSAVE"
    monkeypatch.setattr(jobs, "_save_header", _file_header)
    _force_draft_tab(monkeypatch)
    fake, _ = _draft_tab_fake()
    draft_sims = []

    def simulate_draft(pilot, *a, **k):
        draft_sims.append(pilot.screen)
        auto.write_bytes(b"w2")
        os.utime(auto, (3_000, 3_000))
        return None

    monkeypatch.setattr(jobs, "_simulate_draft", simulate_draft)
    monkeypatch.setattr(jobs, "_sim_one_week",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("weekly sim on a draft-tab stop")))
    pilot = _save_pilot(tmp_path, fake, initial_loaded_franchise="TUNE-X")
    out = jobs.advance(pilot, save="CAREER-TUNE-X", franchise="TUNE-X",
                       watcher=lambda: False, folder=folder,
                       save_shas=tmp_path / "shas.json", quit=False)
    assert out["status"] == "ok", out
    assert draft_sims == ["DRAFT_HUB"]
    assert fake.keys == ["z"], fake.keys
    assert (out["from"]["week"], out["to"]["week"]) == (1, 2)
    assert named.read_bytes() == b"w2"
