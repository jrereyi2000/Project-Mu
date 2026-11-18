"""The pilot's preflight (M-1843 item 2; MADDEN_PILOT.md §5.7) against fake processes and files.

Every check is proven twice: the failure it refuses with one named cause, and the healthy answer
that lets the run go on. No PC, no database, no pack: the probes are injected (`ea_state`,
`pack_state_info`, `record_state`, `madden`) or monkeypatched, which is why `jobs.machine_evidence`
is False under pytest — the preflight never reads JR's machine from a test.
"""
import json
import os

import pytest

import pipeline.notify
from tools.madden_pilot import jobs
from tools.madden_pilot.__main__ import ScriptedMadden
from tools.madden_pilot.navigate import Pilot
from tools.madden_pilot.screens import load_catalog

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


def fake_madden(start="MAIN_MENU", tiles=("TUNE-X",)):
    log = []
    return ScriptedMadden(CAT, start=start, tiles=tiles, out=log.append), log


def make_pilot(tmp_path, fake):
    return Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight)


def result_json(tmp_path):
    return json.loads((tmp_path / "result.json").read_text())


# The pieces of a machine's state, as the probes report them.
EA_OK = {"process": True, "window": "EA", "critical_offline": False, "log": "EADesktop.log"}
EA_GONE = {"process": False, "window": "", "critical_offline": None, "log": None}
EA_STUCK = {"process": True, "window": "", "critical_offline": True, "log": "EADesktop.log"}
EA_WINDOWLESS_OK = {"process": True, "window": "", "critical_offline": False, "log": "EADesktop.log"}
EA_UNKNOWN = {"process": None, "window": None, "critical_offline": None, "log": None}


def packs_with(*names, selected="Mu Base"):
    return {"pack": names[0] if names else None, "present": bool(names), "packs": list(names),
            "selected": selected, "config": "/mnt/c/Users/x/AppData/Local/MMC/manager_config.json",
            "writes_base": False,
            "moddata": {"path": "/mnt/c/ModData/Mu Test", "files": 0, "newest_ns": 0}}


def healthy(folder, save=None, pack="Mu Test"):
    return dict(ea=EA_OK, manager=False, madden=False, packs=packs_with(pack, "Mu Base"),
                offline=False,
                record={"path": None, "tile": None, "answer": "none"})


def run_checks(pilot, folder, launching=True, save=None, make_save=True, pack="Mu Test", **probe):
    """`machine_preflight` with a healthy machine, overridden by whatever `probe` names."""
    options = healthy(folder, save=save, pack=pack)
    options.update(probe)
    if save and make_save and folder.is_dir():
        (folder / save).write_bytes(b"x")
    return jobs.machine_preflight(pilot, folder=folder, save=save, launching=launching, pack=pack,
                                  **options)


def preflight_for(**probe):
    """The job-level `preflight_state` for the same overrides."""
    return {"preflight_state": probe}


# ------------------------------------------------------------------------- the checks themselves
def test_a_healthy_machine_passes_and_every_check_reports_its_answer(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, pack="Mu Test", save="CAREER-TUNE-X",
                         launching=True, manager=False, madden=False)
    assert summary["ok"] and summary["refusal"] is None
    names = [c["check"] for c in summary["checks"]]
    assert names == ["game", "ea-client", "ea-offline-mode", "mod-manager", "pack", "saves",
                     "loaded-record"]
    by = {c["check"]: c for c in summary["checks"]}
    assert by["ea-client"]["answer"] == "ok" and by["ea-client"]["window"] == "EA"
    assert by["ea-offline-mode"]["answer"] == "ok" and by["ea-offline-mode"]["offline_mode"] is False
    assert by["mod-manager"]["answer"] == "ok" and by["mod-manager"]["running"] is False
    assert by["pack"]["answer"] == "ok" and by["pack"]["present"] is True
    assert by["saves"]["answer"] == "ok" and by["saves"]["present"] is True
    assert by["saves"]["folder"] == str(tmp_path)
    assert by["loaded-record"]["answer"] == "none"


def test_no_ea_desktop_is_one_named_refusal(tmp_path):
    # M-1783: the Mod Manager hands the launch to EA Desktop, so with no client no window can come.
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, ea=EA_GONE)
    assert summary["ok"] is False
    assert "EA Desktop (EADesktop.exe) is not running" in summary["refusal"]
    assert {c["check"]: c for c in summary["checks"]}["ea-client"]["answer"] == "refused"


def test_a_windowless_critical_offline_client_is_refused(tmp_path):
    # The measured stuck state (2026-11-16): signed in, no window at all, its own log saying so.
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, ea=EA_STUCK)
    assert summary["ok"] is False
    assert "criticalOffline" in summary["refusal"] and "restart EA Desktop" in summary["refusal"]


def test_a_windowless_client_that_is_not_offline_is_recorded_not_refused(tmp_path):
    # §5.4's rule holds: one reading alone does not separate healthy from stuck, so only the pair
    # (no window AND criticalOffline) refuses. The warning names what was seen.
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, ea=EA_WINDOWLESS_OK)
    assert summary["ok"] is True
    entry = {c["check"]: c for c in summary["checks"]}["ea-client"]
    assert entry["answer"] == "warn" and "criticalOffline" in entry["note"]


def test_ea_evidence_that_cannot_be_read_never_refuses(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, ea=EA_UNKNOWN, manager=None, packs=None)
    assert summary["ok"] is True
    by = {c["check"]: c for c in summary["checks"]}
    assert by["ea-client"]["answer"] == "unknown"
    assert by["mod-manager"]["answer"] == "unknown"
    assert by["pack"]["answer"] == "unknown"


def test_a_leftover_mod_manager_is_refused_before_anything_starts(tmp_path):
    ran = []
    pilot = make_pilot(tmp_path, fake_madden()[0])
    out = jobs.launch(pilot, pack="Mu Test", run=ran.append, madden_running=lambda: False,
                      manager_running=lambda: False, folder=tmp_path,
                      preflight_state={"ea": EA_OK, "packs": packs_with("Mu Test"), "manager": True})
    assert out["status"] == "refused"
    assert "MMCModManager.exe is already open" in out["why"]
    assert ran == [] and pilot.driver.keys == []


def test_a_missing_saves_folder_is_refused_when_the_machine_can_be_read(tmp_path, monkeypatch):
    # Under pytest `machine_evidence()` is False (the folder is the caller's own), so this test says
    # it may judge the machine: the refusal is the live one.
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    pilot = make_pilot(tmp_path, fake_madden()[0])
    missing = tmp_path / "no-such-saves"
    summary = run_checks(pilot, missing)
    assert summary["ok"] is False
    assert "does not exist" in summary["refusal"] and str(missing) in summary["refusal"]


def test_an_unreadable_saves_folder_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-X").write_bytes(b"x")
    saves.chmod(0o000)
    try:
        pilot = make_pilot(tmp_path, fake_madden()[0])
        summary = run_checks(pilot, saves, save="CAREER-TUNE-X", make_save=False)
        entry = {c["check"]: c for c in summary["checks"]}["saves"]
        if os.geteuid() == 0:                    # root can list anything: the check cannot fail
            pytest.skip("running as root: an unreadable folder is still listable")
        assert summary["ok"] is False and "cannot be listed" in summary["refusal"]
        assert entry["readable"] is False
    finally:
        saves.chmod(0o755)


def test_a_save_that_is_not_in_the_folder_is_named(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, save="CAREER-TUNE-X", make_save=False)
    assert summary["ok"] is False and "no save CAREER-TUNE-X in" in summary["refusal"]


def test_the_saves_check_records_the_maddens_a_saves_dir_override(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    monkeypatch.setenv("MADDEN_SAVES_DIR", str(tmp_path))
    (tmp_path / "CAREER-TUNE-X").write_bytes(b"x")
    summary = run_checks(make_pilot(tmp_path / "run", fake_madden()[0]), tmp_path, save="CAREER-TUNE-X")
    entry = {c["check"]: c for c in summary["checks"]}["saves"]
    assert summary["ok"] is True
    assert entry["exists"] is True and entry["readable"] is True
    assert entry["env"] == str(tmp_path) and entry["present"] is True


def test_a_pack_the_manager_does_not_hold_is_refused_with_the_ones_it_does(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, pack="Mu Test",
                         packs={"pack": "Mu Test", "present": False, "packs": ["Mu Base", "Mu Tune"],
                                "selected": "Mu Base", "config": "/mnt/c/manager_config.json"})
    assert summary["ok"] is False
    assert "not in the Mod Manager's config" in summary["refusal"]
    assert "Mu Base, Mu Tune" in summary["refusal"]


def test_the_pack_check_answers_which_state_the_run_touches(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, pack="Mu Test",
                         packs=packs_with("Mu Base", "Mu Test"))
    entry = {c["check"]: c for c in summary["checks"]}["pack"]
    assert entry["answer"] == "ok" and entry["writes_base"] is False
    assert entry["selected"] == "Mu Base" and entry["moddata"]["files"] == 0
    base = jobs.pack_state("Mu Base", reader=lambda: {"packs": ["Mu Base"], "selected": "Mu Test"})
    assert base["writes_base"] is True               # `Mu Base` is the one pack a run writes itself


def test_a_record_that_contradicts_the_running_game_is_refused(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    record = {"path": str(tmp_path / ".loaded_franchise.json"), "tile": "TUNE-Y",
              "answer": "contradicts", "save": "TUNE-X"}
    summary = run_checks(pilot, tmp_path, save="CAREER-TUNE-X", record=record)
    assert summary["ok"] is False
    assert "TUNE-X was asked for but the running game has 'TUNE-Y' open" in summary["refusal"]
    assert "quit that franchise first" in summary["refusal"]


def test_a_stale_record_is_recorded_and_lets_the_run_go(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    record = {"path": str(tmp_path / ".loaded_franchise.json"), "tile": "TUNE-Y",
              "answer": "stale", "save": "TUNE-X", "note": "left by an earlier Madden instance"}
    summary = run_checks(pilot, tmp_path, save="CAREER-TUNE-X", record=record)
    assert summary["ok"] is True
    entry = {c["check"]: c for c in summary["checks"]}["loaded-record"]
    assert entry["answer"] == "stale" and entry["tile"] == "TUNE-Y"


def test_a_drive_job_refuses_when_madden_is_not_running(tmp_path):
    # `sim-season` and `advance` press keys on the game already on screen; with no game there is
    # nothing to press, which used to be discovered on the first look.
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, launching=False, madden=False, save="CAREER-TUNE-X")
    assert summary["ok"] is False
    assert "Madden is not running (Madden27.exe)" in summary["refusal"]
    ok = run_checks(pilot, tmp_path, launching=False, madden=True, save="CAREER-TUNE-X")
    assert ok["ok"] is True


def test_no_preflight_and_a_dry_run_skip_every_check(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    off = jobs.machine_preflight(pilot, folder=tmp_path, enabled=False, ea=EA_GONE)
    assert off["ok"] is True and off["skipped"] == "--no-preflight" and off["checks"] == []
    pilot.dry_run = True
    dry = jobs.machine_preflight(pilot, folder=tmp_path, ea=EA_GONE)
    assert dry["ok"] is True and dry["skipped"] == "dry run"


# ------------------------------------------------------------------------- the probes
def test_process_running_parses_one_tasklist_call(monkeypatch):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)

    class Out:
        returncode = 0
        stdout = ('"MMCModManager.exe","1234","Console","1","200,000 K"\r\n'
                  '"EADesktop.exe","5678","Console","1","90,000 K"\r\n')

    calls = []

    def runner(argv, **kw):
        calls.append((argv, kw))
        return Out()

    found = jobs.process_running(["EADesktop.exe", "Madden27.exe"], runner=runner)
    assert found == {"EADesktop.exe": True, "Madden27.exe": False}
    assert calls[0][0][1:] == ["/FO", "CSV", "/NH"] and calls[0][0][0].endswith("tasklist.exe")


def test_process_running_is_unknown_when_tasklist_cannot_be_run():
    def runner(argv, **kw):
        raise OSError("no tasklist here")

    assert jobs.process_running(["EADesktop.exe"], runner=runner) is None


def test_ea_client_state_reads_process_window_and_log_together(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    monkeypatch.setattr(jobs, "process_running", lambda names: {"EADesktop.exe": True})
    monkeypatch.setattr(jobs, "ea_main_window", lambda **kw: "EA")
    monkeypatch.setattr(jobs, "ea_critical_offline",
                        lambda directory=None: {"value": True, "file": "EADesktop.log"})
    state = jobs.ea_client_state()
    assert state == {"process": True, "window": "EA", "critical_offline": True,
                     "log": "EADesktop.log"}


def test_ea_main_window_wants_a_titled_unminimised_window_of_that_process(monkeypatch):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    windows = [{"exe": "C:\\Program Files\\EA Desktop\\EADesktop.exe", "title": "", "minimized": False},
               {"exe": "EADesktop.exe", "title": "EA", "minimized": True},
               {"exe": "notepad.exe", "title": "EA", "minimized": False}]
    caller = lambda cmd: {"ok": True, "windows": windows}      # noqa: E731
    assert jobs._windows_by_exe(jobs.EA_PROCESS, caller=caller) == [("", False), ("EA", True)]
    assert jobs.ea_main_window(caller=caller) == ""
    windows.append({"exe": "EADesktop.exe", "title": "EA", "minimized": False})
    assert jobs.ea_main_window(caller=caller) == "EA"


def test_ea_main_window_is_unknown_when_the_driver_cannot_list(monkeypatch):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)

    def boom(cmd):
        raise RuntimeError("no driver")

    assert jobs.ea_main_window(caller=boom) is None


def test_ea_critical_offline_reads_the_last_field_in_the_newest_log(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    (tmp_path / "EALaunchHelper.log").write_text(
        '{"authenticated":false,"criticalOffline":true}\n'
        '{"authenticated":true,"criticalOffline":false}\n')
    (tmp_path / "EADesktop.log").write_text("older, not the newest\n")
    os.utime(tmp_path / "EADesktop.log", (1_000_000, 1_000_000))
    state = jobs.ea_critical_offline(tmp_path)
    assert state and state["value"] is False            # the last reading wins, not the first
    assert state["file"].endswith("EALaunchHelper.log")


def test_ea_critical_offline_says_nothing_without_a_field(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    (tmp_path / "EADesktop.log").write_text("a log with nothing to say\n")
    assert jobs.ea_critical_offline(tmp_path) is None
    assert jobs.ea_critical_offline(tmp_path / "nope") is None


def test_pack_state_reads_the_managers_own_config(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    config = tmp_path / "manager_config.json"
    config.write_text(json.dumps({"Games": {"Madden NFL 27": {
        "Packs": {"Mu Base": "a.fbmod:True", "Mu Test": "a.fbmod:True|Mu_Buf12.fbmod:True"},
        "Options": {"SelectedPack": "Mu Base"}}}}))

    def reader():
        with open(config, encoding="utf-8-sig") as fh:
            game = json.load(fh)["Games"]["Madden NFL 27"]
        return {"config": str(config), "packs": sorted(game["Packs"]),
                "selected": game["Options"]["SelectedPack"]}

    state = jobs.pack_state("Mu Test", reader=reader, moddata=tmp_path / "ModData")
    assert state["present"] is True and state["selected"] == "Mu Base"
    assert state["packs"] == ["Mu Base", "Mu Test"] and state["writes_base"] is False
    assert jobs.pack_state("Mu Nope", reader=reader)["present"] is False


def test_a_loaded_record_is_only_a_contradiction_when_it_is_pinned_to_the_running_game(tmp_path):
    path = tmp_path / ".loaded_franchise.json"
    path.write_text(json.dumps({"tile": "TUNE-Y", "process": None}))
    # Unpinned (no instance in it): stale, and the launch clears it on the way past.
    stale = jobs.loaded_record_state("CAREER-TUNE-X", path, reader=lambda p: "TUNE-Y")
    assert stale["answer"] == "stale"
    path.write_text(json.dumps({"tile": "TUNE-Y", "process": {"pid": 12, "started": "x"}}))
    pinned = jobs.loaded_record_state("CAREER-TUNE-X", path, reader=lambda p: "TUNE-Y")
    assert pinned["answer"] == "contradicts" and pinned["tile"] == "TUNE-Y"
    # The same instance, but the requested save is the tile it holds: nothing to say.
    same = jobs.loaded_record_state("CAREER-TUNE-Y", path, reader=lambda p: "TUNE-Y")
    assert same["answer"] == "ok"
    # A stale instance (its identity no longer matches) is not a contradiction either.
    gone = jobs.loaded_record_state("CAREER-TUNE-X", path, reader=lambda p: None)
    assert gone["answer"] == "stale"


# ------------------------------------------------------------------------- wiring into the jobs
def test_launch_refuses_on_the_preflight_and_records_it_in_result_json(tmp_path, notices):
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      preflight_state={"ea": EA_GONE})
    assert out["status"] == "refused"
    assert "EA Desktop (EADesktop.exe) is not running" in out["why"]
    assert ran == []                                  # nothing was started
    saved = result_json(tmp_path)
    assert saved["status"] == "refused"
    assert [c["check"] for c in saved["preflight"]["checks"]][0] == "game"
    assert {c["check"]: c for c in saved["preflight"]["checks"]}["ea-client"]["answer"] == "refused"


def test_a_healthy_launch_records_the_preflight_on_the_result(tmp_path, notices):
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      preflight_state={"ea": EA_OK, "packs": packs_with("Mu Test")})
    assert out["status"] == "ok", out
    assert len(ran) == 1
    assert out["preflight"]["ok"] is True
    assert {c["check"]: c for c in out["preflight"]["checks"]}["ea-client"]["window"] == "EA"
    assert result_json(tmp_path)["preflight"]["ok"] is True


def test_launch_no_preflight_still_starts(tmp_path, notices):
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      preflight=False, preflight_state={"ea": EA_GONE})
    assert out["status"] == "ok" and len(ran) == 1
    assert out["preflight"]["skipped"] == "--no-preflight"


def test_boot_game_refuses_on_the_preflight_before_parking_or_loading(tmp_path, notices):
    fake, _ = fake_madden(start="FRANCHISE_LIST")
    (tmp_path / "CAREER-TUNE-X").write_bytes(b"x")
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path, run=lambda argv: None, madden_running=lambda: False,
                         manager_running=lambda: False, preflight_state={"ea": EA_STUCK})
    assert out["status"] == "refused"
    assert "criticalOffline" in out["why"]
    assert fake.keys == [] and fake.looks == 0       # not one look at the game


def test_sim_season_and_advance_refuse_on_the_preflight_when_madden_is_not_running(tmp_path, notices):
    fake, _ = fake_madden(start="FRANCHISE_LIST")
    (tmp_path / "CAREER-TUNE-X").write_bytes(b"x")
    sim = jobs.sim_season(make_pilot(tmp_path / "sim", fake), save="CAREER-TUNE-X", to="week 2",
                          watcher=lambda: False, folder=tmp_path,
                          preflight_state={"madden": False})
    assert sim["status"] == "refused" and "Madden is not running" in sim["why"]
    adv = jobs.advance(make_pilot(tmp_path / "adv", fake), save="CAREER-TUNE-X",
                       watcher=lambda: False, folder=tmp_path,
                       preflight_state={"madden": False})
    assert adv["status"] == "refused" and "Madden is not running" in adv["why"]
    assert fake.keys == []
    assert result_json(tmp_path / "adv")["preflight"]["ok"] is False


def test_every_wired_job_takes_the_no_preflight_and_load_stall_flags():
    parser = jobs and __import__("tools.madden_pilot.__main__", fromlist=["build_parser"]).build_parser()
    for job in ("launch", "boot-game", "sim-season", "advance"):
        args = parser.parse_args([job, "--no-preflight", *(["--save", "CAREER-TUNE-X"]
                                                          if job != "launch" else [])])
        assert args.no_preflight is True, job
    launch = parser.parse_args(["launch", "--load-stall", "90"])
    assert launch.load_stall == 90
    boot = parser.parse_args(["boot-game", "--save", "CAREER-TUNE-X"])
    assert boot.load_stall == jobs.LOAD_STALL


# ------------------------------------------------- the preflight's place in the run order
def test_boot_game_recovers_a_crashed_park_before_the_preflight_judges_the_saves(tmp_path, notices):
    """audit A1 MED-1: `boot_game` ran `machine_preflight` before `recover_park`.

    A `boot-game --park-saves` run that crashes leaves the other saves in `Mu Saves Parked/
    <timestamp>/`. The next run is refused by its own preflight — "no save CAREER-TUNE-B in the
    saves folder (clone-save first)" — for a save that is simply parked, and `recover_park` (which
    would have put it back) never ran. `sim-season` and `advance` already recover first.

    Red on the parent: the refusal above, with `CAREER-TUNE-B` still parked.
    """
    fake, _ = fake_madden(start="FRANCHISE_LIST", tiles=("TUNE-B",))
    folder = tmp_path / "saves"
    folder.mkdir()
    (folder / "CAREER-TUNE-A").write_bytes(b"a")
    (folder / "CAREER-TUNE-B").write_bytes(b"b")
    parked = jobs.park_saves("CAREER-TUNE-A", folder=folder, watch=lambda: False)
    assert parked["ok"] and parked["moved"] == ["CAREER-TUNE-B"], parked
    assert not (folder / "CAREER-TUNE-B").exists()          # the crashed run left it parked
    out = jobs.boot_game(make_pilot(tmp_path / "run", fake), save="CAREER-TUNE-B",
                         watcher=lambda: False, folder=folder, run=lambda argv: None,
                         madden_running=lambda: False, manager_running=lambda: False,
                         preflight_state=healthy(folder, pack="Mu Test"))
    assert (folder / "CAREER-TUNE-B").exists(), "recover_park did not run before the preflight"
    assert "clone-save first" not in str(out.get("why") or ""), out
    assert out["status"] != "refused", out
    assert out["park_recovery"] and out["preflight"]["ok"] is True


def test_a_post_preflight_refusal_keeps_the_preflight_on_result_json(tmp_path, notices):
    """audit A1 LOW-2: `boot_game`'s own refusals after the preflight dropped its answers.

    `MADDEN_PILOT.md` §5.7: every check's answer travels on `result.json`'s `preflight`. `@job`
    only merges `progress` when a `PilotStop` escapes, and `boot_game` returns these refusals
    itself, so the field vanished exactly where a reader needs it.

    Red on the parent: `"preflight" in result.json` was False.
    """
    fake, _ = fake_madden(start="HUB_WEEKLY")
    (tmp_path / "CAREER-TUNE-X").write_bytes(b"x")
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path, run=lambda argv: None, madden_running=lambda: False,
                         manager_running=lambda: False,
                         preflight_state=healthy(tmp_path, save="CAREER-TUNE-X", pack="Mu Test"))
    assert out["status"] == "refused" and "already loaded" in out["why"], out
    saved = result_json(tmp_path)
    assert saved["preflight"]["ok"] is True
    assert "preflight" in out and out["preflight"]["ok"] is True
