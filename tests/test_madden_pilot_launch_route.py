"""EA Desktop's offline mode and the direct launch route (builder-63, 2026-11-18; M-1917, M-1987).

Two additions to the pilot, both offline here and both proved against fakes:

* the preflight's `ea-offline-mode` row — EA's own `"offline": true|false` telemetry field in its
  client log, read last-reading-wins and only from a fresh log, refusing with "turn EA Desktop's
  offline mode off" and passing (with a note) when there is no evidence. The helper's shared-RTP
  splash lines are **not** the signal: measured on this box the gate is true on online launches too.
* `--direct-exe` — the opt-in launch route that verifies MMC's applied pack state and starts
  `Madden27.exe` itself, recording `launch_route: "direct-exe"` (an MMC launch records `"mmc"`) and
  keeping the four launch caps.

No PC, no database, no pack: every probe is injected or points at a temp directory, and
`jobs.machine_evidence` is false under pytest.
"""
import json
import os

import pytest

import pipeline.notify
from tools.madden_pilot import jobs
from tools.madden_pilot.__main__ import build_parser
from tests.test_madden_pilot_preflight import (EA_GONE, EA_OK, fake_madden, healthy, make_pilot,
                                               packs_with, result_json, run_checks)


@pytest.fixture(autouse=True)
def no_real_watcher(monkeypatch):
    def boom():
        raise AssertionError("tests must not run the real watcher check")
    monkeypatch.setattr(jobs, "watcher_running", boom)


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


def telemetry(offline, authenticated=True, critical=False):
    """One EA telemetry event line, shaped like the measured ones in `EADesktop.log`."""
    return ('[2026-11-18T13:24:23.965Z]\tPID: 26680\tINFO\tTelemetry Event [heartbeat]: '
            f'[{{"appUptime":1.0,"authenticated":{str(authenticated).lower()},'
            f'"criticalOffline":{str(critical).lower()},"offline":{str(offline).lower()},'
            '"params":{"sdur":300}}]')


def applied_pack(pack="Mu Test", files=326, present=True, active=True):
    """A pack the manager holds, with its applied `ModData` tree where the direct route needs it.

    `active` is `datapath.old`'s reading: True (the default) means it names `pack`, False means
    nothing proves which pack is applied, and a string is the pack it wrongly names."""
    state = packs_with(pack, "Mu Base") if present else {
        "pack": pack, "present": False, "packs": ["Mu Base"], "selected": "Mu Base",
        "config": "/mnt/c/manager_config.json", "writes_base": False, "moddata": None}
    state["moddata"] = {"path": f"/mnt/c/ModData/{pack}", "files": files, "newest_ns": 1}
    state["active"] = pack if active is True else (None if active is False else active)
    return state


def offline_ready(monkeypatch):
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)


def direct_exe(tmp_path, name="Madden27.exe"):
    path = tmp_path / "game" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    return path


# ------------------------------------------------------------------ EA's own offline-mode signal
def test_the_clients_own_offline_field_is_the_signal(monkeypatch, tmp_path):
    offline_ready(monkeypatch)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "EADesktop.log").write_text(telemetry(True) + "\n")
    state = jobs.ea_offline_mode(logs, config_root=tmp_path / "cfg")
    assert state["value"] is True and state["source"] == "log"
    assert state["file"].endswith("EADesktop.log")


def test_the_last_offline_reading_wins(monkeypatch, tmp_path):
    offline_ready(monkeypatch)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "EADesktop.log").write_text(telemetry(True) + "\n" + telemetry(False) + "\n")
    assert jobs.ea_offline_mode(logs, config_root=tmp_path / "cfg")["value"] is False


def test_a_log_with_only_critical_offline_says_nothing(monkeypatch, tmp_path):
    """M-1917's caveat, pinned: `criticalOffline` is a different field and is never offline mode."""
    offline_ready(monkeypatch)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "EADesktop.log").write_text(
        '{"authenticated":true,"criticalOffline":true}\n'
        'criticalOffline: true\n'
        '{"criticalOffline":true,"offlineMode":"unknown"}\n')
    assert jobs.ea_offline_mode(logs, config_root=tmp_path / "cfg") is None


def test_a_stale_log_is_not_evidence(monkeypatch, tmp_path):
    """A `true` from a session that ended days ago must not refuse a healthy client today."""
    offline_ready(monkeypatch)
    logs = tmp_path / "logs"
    logs.mkdir()
    path = logs / "EADesktop.log"
    path.write_text(telemetry(True) + "\n")
    old = 1_600_000_000
    os.utime(path, (old, old))
    assert jobs.ea_offline_mode(logs, config_root=tmp_path / "cfg") is None


def test_the_clients_config_can_state_offline_mode(monkeypatch, tmp_path):
    offline_ready(monkeypatch)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "settings.json").write_text('{"offlineMode": true}\n')
    state = jobs.ea_offline_mode(tmp_path / "no-logs", config_root=cfg)
    assert state["value"] is True and state["source"] == "config"


def test_the_shared_rtp_splash_is_not_offline_mode(monkeypatch, tmp_path):
    """Measured on JR's box 2026-11-18: `rtp_shared_splash` is a gate that is true, and
    `Splash window started` is logged, on online launches too — so the splash is not the signal."""
    offline_ready(monkeypatch)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "EALaunchHelper.log").write_text(
        "Splash window started\n"
        "Shared RTP splash is waiting for launch lifecycle events\n"
        '[{"params":{"gate":"rtp_shared_splash","gateValue":"true"},"offline":false}]\n')
    assert jobs.ea_offline_mode(logs, config_root=tmp_path / "cfg") is None


def test_missing_evidence_is_no_answer(monkeypatch, tmp_path):
    offline_ready(monkeypatch)
    assert jobs.ea_offline_mode(tmp_path / "nothing", config_root=tmp_path / "cfg") is None
    # And under pytest's own rule the live probe never reads JR's machine.
    monkeypatch.setattr(jobs, "machine_evidence", lambda: False)
    assert jobs.ea_offline_mode() is None


# ------------------------------------------------------------------------- the preflight's row
def test_offline_mode_on_is_reported_not_refused(tmp_path):
    """D38 (JR 2026-11-19): offline mode is a supported environment. Since the splash is dismissed
    once `Madden27.exe` exists, the row reports the state and the launch proceeds — the old refusal
    is gone."""
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, offline={"value": True, "source": "log",
                                                   "file": "EADesktop.log",
                                                   "evidence": "EA Desktop's own log states "
                                                               "offline mode true"})
    assert summary["ok"] is True, summary["refusal"]
    row = {c["check"]: c for c in summary["checks"]}["ea-offline-mode"]
    assert row["answer"] == "warn" and row["offline_mode"] is True
    assert "supported" in row["note"]
    assert row["file"] == "EADesktop.log"


def test_offline_mode_off_passes_and_the_row_records_it(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, offline={"value": False, "source": "log",
                                                   "file": "EADesktop.log"})
    assert summary["ok"] is True
    row = {c["check"]: c for c in summary["checks"]}["ea-offline-mode"]
    assert row["answer"] == "ok" and row["offline_mode"] is False


def test_missing_offline_evidence_passes_and_says_so(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, offline=None)
    assert summary["ok"] is True
    row = {c["check"]: c for c in summary["checks"]}["ea-offline-mode"]
    assert row["answer"] == "unknown" and "not refused" in row["note"]


def test_the_direct_route_skips_both_ea_checks(tmp_path):
    """The direct route starts the game itself, so a client EA Desktop never touches cannot refuse it."""
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, ea=EA_GONE, ea_handoff=False, offline={"value": True})
    assert summary["ok"] is True, summary
    by = {c["check"]: c for c in summary["checks"]}
    assert by["ea-client"]["answer"] == "skipped" and by["ea-offline-mode"]["answer"] == "skipped"


def test_the_offline_state_lands_on_result_json(tmp_path, notices):
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      preflight_state={"ea": EA_OK, "packs": packs_with("Mu Test"),
                                       "offline": {"value": True, "file": "EADesktop.log",
                                                   "evidence": "offline mode true"}})
    assert out["status"] == "ok", out
    assert ran == [jobs.launch_command("Mu Test")]
    saved = result_json(tmp_path)
    row = {c["check"]: c for c in saved["preflight"]["checks"]}["ea-offline-mode"]
    assert row["answer"] == "warn" and row["offline_mode"] is True


# ---------------------------------------------------------------------------- the direct route
def test_the_direct_route_records_its_route_pack_state_and_caps(tmp_path, notices):
    exe = direct_exe(tmp_path)
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      direct_exe=str(exe), packs=applied_pack("Mu Test"),
                      preflight_state={"ea": EA_OK, "packs": applied_pack("Mu Test"),
                                       "record": {"path": None, "tile": None, "answer": "none"}})
    assert out["status"] == "ok", out
    assert out["launch_route"] == "direct-exe"
    assert out["launch_start"] == "direct-exe"
    assert out["command"] == jobs.direct_exe_command(str(exe))
    assert ran == [jobs.direct_exe_command(str(exe))]
    assert out["cwd"] == str(exe.parent)
    caps = out["launch_caps"]
    assert caps["timeout"] == jobs.LAUNCH_TIMEOUT and caps["grace"] == jobs.MANAGER_EXIT_GRACE
    assert caps["stall"] == jobs.LAUNCH_STALL and caps["load_stall"] == jobs.LOAD_STALL
    assert out["direct_state"]["applied"] is True and out["direct_exe"] == str(exe)
    by = {c["check"]: c for c in out["preflight"]["checks"]}
    assert by["ea-client"]["answer"] == "skipped"
    # The saved receipt says which route ran, so it can never be read as an MMC launch.
    assert result_json(tmp_path)["launch_route"] == "direct-exe"


def test_the_direct_route_records_a_missing_datapath_without_failing_applied(tmp_path, notices,
                                                                            monkeypatch):
    """The direct route starts `Madden27.exe` itself, with no arguments. Its proof of the applied
    pack is `direct_state` (manager config, a nonempty tree and `datapath.old` naming the pack),
    taken before the start, so the measured absence of `-dataPath` is recorded with a note and
    does not turn a tree MMC really applied into `applied_verified: false`."""
    from tests.test_madden_pilot_jobs import applied_tree, pack_config

    exe = direct_exe(tmp_path)
    manager = tmp_path / "MMC"
    manager.mkdir()
    monkeypatch.setenv("MMC_CONFIG", pack_config(tmp_path))
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(tmp_path / "ModData"))
    monkeypatch.setenv("MMC_MANAGER_DIR", str(manager))
    monkeypatch.delenv("MU_LAUNCH_TASK", raising=False)
    applied_tree(tmp_path)
    fake, _ = fake_madden(start="MAIN_MENU")
    identity = {"pid": 111, "started": 1000.0, "name": "Madden27.exe",
                "command_line": '"C:\\Games\\Madden27.exe"', "data_path": None}
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=lambda argv: None,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      direct_exe=str(exe), packs=applied_pack("Mu Test"),
                      process_identity=lambda: identity, preflight=False)
    assert out["status"] == "ok", out
    assert out["launch_route"] == "direct-exe" and out["direct_exe"] == str(exe)
    assert out["data_path_expected"] == "ModData\\Mu Test" and out["data_path_actual"] is None
    assert out["data_path_verified"] is False
    assert "direct-exe" in out["data_path_note"] and "datapath.old" in out["data_path_note"]
    assert out["applied_verified"] is True and out["applied"]["verified"] is True
    assert "reason" not in out["applied"]


def test_a_missing_direct_exe_is_refused_before_a_key_or_a_start(tmp_path, notices):
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      direct_exe=str(tmp_path / "nope" / "Madden27.exe"),
                      packs=applied_pack("Mu Test"),
                      preflight_state={"ea": EA_OK, "packs": applied_pack("Mu Test")})
    assert out["status"] == "refused"
    assert "is not on this machine" in out["why"] and "Madden27.exe" in out["why"]
    assert ran == [] and fake.keys == [] and fake.looks == 0
    assert out["launch_route"] == "direct-exe" and out["launch_caps"]["timeout"]
    assert out["launch_start"] == "direct-exe"


def test_a_direct_start_needs_the_pack_applied(tmp_path, notices):
    exe = direct_exe(tmp_path)
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      direct_exe=str(exe), packs=applied_pack("Mu Test", files=0),
                      preflight_state={"ea": EA_OK, "packs": applied_pack("Mu Test", files=0)})
    assert out["status"] == "refused"
    assert "apply it through MMC once" in out["why"] and "holds no files" in out["why"]
    assert ran == [] and fake.keys == []


def test_a_direct_start_needs_a_pack_the_manager_holds(tmp_path, notices):
    """With `--no-preflight` the route's own pack check is what refuses (the preflight's `pack` row
    names the same state when the preflight runs)."""
    exe = direct_exe(tmp_path)
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    state = applied_pack("Mu Test", present=False)
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      direct_exe=str(exe), packs=state, preflight=False)
    assert out["status"] == "refused"
    assert "does not hold it" in out["why"] and ran == [] and fake.keys == []


def test_a_direct_start_still_refuses_a_leftover_manager(tmp_path, notices):
    """Two managers race `ModData`, and the pack the direct route relies on is MMC's own state."""
    exe = direct_exe(tmp_path)
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      direct_exe=str(exe), packs=applied_pack("Mu Test"),
                      preflight_state={"ea": EA_OK, "packs": applied_pack("Mu Test"),
                                       "manager": True})
    assert out["status"] == "refused" and "MMCModManager.exe is already open" in out["why"]
    assert ran == []


def test_an_mmc_launch_still_records_the_mmc_route(tmp_path, notices):
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      preflight_state={"ea": EA_OK, "packs": packs_with("Mu Test")})
    assert out["status"] == "ok", out
    assert out["launch_route"] == "mmc" and out["direct_exe"] is None
    assert out["command"] == jobs.launch_command("Mu Test") and ran == [out["command"]]
    assert out["launch_caps"]["stall"] == jobs.LAUNCH_STALL


def test_boot_game_runs_the_direct_route_and_records_it(tmp_path, notices):
    exe = direct_exe(tmp_path)
    (tmp_path / "CAREER-TUNE-X").write_bytes(b"x")
    fake, _ = fake_madden(start="BOOT_SPLASH", tiles=("ALLUSER", "TUNE-X"))
    ran = []
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", pack="Mu Test",
                         watcher=lambda: False, folder=tmp_path / "none", run=ran.append,
                         madden_running=lambda: False, manager_running=lambda: False,
                         direct_exe=str(exe), packs=applied_pack("Mu Test"),
                         preflight_state=dict(healthy(tmp_path / "none", pack="Mu Test"),
                                              packs=applied_pack("Mu Test")))
    assert out["status"] == "ok", out
    assert out["launch_route"] == "direct-exe", out
    cold = {c["check"]: c for c in out["screen_checks"]}["cold-boot"]
    assert cold["command"] == jobs.direct_exe_command(str(exe)) and ran == [cold["command"]]
    assert out["screen"] == "GAME_PREGAME_READY" and out["direct_state"]["applied"] is True


def test_both_launching_jobs_take_the_direct_exe_flag():
    parser = build_parser()
    launch = parser.parse_args(["launch", "--direct-exe", r"C:\Games\Madden27.exe"])
    assert launch.direct_exe == r"C:\Games\Madden27.exe"
    boot = parser.parse_args(["boot-game", "--save", "CAREER-TUNE-X",
                             "--direct-exe", "/mnt/c/Games/Madden27.exe"])
    assert boot.direct_exe == "/mnt/c/Games/Madden27.exe"
    # Off by default and never implied.
    assert parser.parse_args(["launch"]).direct_exe is None
    assert parser.parse_args(["boot-game", "--save", "CAREER-TUNE-X"]).direct_exe is None


def test_the_direct_command_starts_the_game_itself():
    argv = jobs.direct_exe_command("/mnt/c/Program Files/EA Games/Madden NFL 27/Madden27.exe")
    assert argv[:4] == [jobs.cmd_exe(), "/c", "start", ""]
    assert argv[4].endswith(r"Madden NFL 27\Madden27.exe") and not argv[4].startswith("/mnt")
    assert jobs.direct_exe_dir("/mnt/c/Games/Madden27.exe") == "/mnt/c/Games"
    # A Windows-form exe is read on the local filesystem and its folder is the WSL form a Linux
    # `Popen(cwd=…)` can enter — never `C:\Games`, which no WSL process can change into
    # (audit-codex P2, M-1995).
    assert jobs.direct_exe_dir(r"C:\Games\Madden27.exe") == "/mnt/c/Games"
    assert jobs.local_path(r"C:\Games\Madden27.exe") == "/mnt/c/Games/Madden27.exe"


# ------------------------------------------------- audit-codex P1 (M-1995): the applied-pack proof
def applied_install(tmp_path, pack="Mu Test", datapath="ModData\\%s" % "Mu Test", files=1):
    """A real temp game install: the exe, an applied `ModData/<pack>` tree and `datapath.old`.

    `datapath=None` leaves the identity record out (nothing proves which pack is applied)."""
    install = tmp_path / "game"
    (install / "ModData" / pack).mkdir(parents=True, exist_ok=True)
    for index in range(files):
        (install / "ModData" / pack / f"link{index}.dat").write_bytes(b"x")
    exe = install / "Madden27.exe"
    exe.write_bytes(b"MZ")
    if datapath is not None:
        (install / jobs.DATAPATH_OLD).write_text(datapath + "\n")
    return exe


def machine_config(monkeypatch, tmp_path, *packs, selected="Mu Base"):
    """The manager's own config, injected through `mod_packs.config_path` (the real reader path)."""
    from pipeline import mod_packs
    config = tmp_path / "manager_config.json"
    config.write_text(json.dumps({"Games": {mod_packs.GAME_PROFILE: {
        "Packs": {name: "a.fbmod:True" for name in packs},
        "Options": {"SelectedPack": selected}}}}))
    monkeypatch.setattr(mod_packs, "config_path", lambda: str(config))
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    return config


def test_a_known_applied_pack_on_the_exes_own_install_runs_once(monkeypatch, tmp_path, notices):
    """The proof is read from the supplied exe's install — not the box's default ModData root."""
    exe = applied_install(tmp_path)
    machine_config(monkeypatch, tmp_path, "Mu Test", "Mu Base")
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      folder=tmp_path, direct_exe=str(exe), preflight=False)
    assert out["status"] == "ok", out
    assert ran == [out["command"]]
    state = out["direct_state"]
    assert state["applied"] is True and state["active"] == "Mu Test"
    assert state["moddata"]["path"] == str(tmp_path / "game" / "ModData" / "Mu Test")
    assert out["launch_route"] == "direct-exe"


def test_a_direct_start_without_an_applied_tree_is_refused(monkeypatch, tmp_path, notices):
    """The audit's case: an absent `ModData/<pack>` tree used to read as `applied: None` and start."""
    exe = applied_install(tmp_path)
    (tmp_path / "game" / "ModData" / "Mu Test").rename(tmp_path / "elsewhere")
    machine_config(monkeypatch, tmp_path, "Mu Test")
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      folder=tmp_path, direct_exe=str(exe), preflight=False)
    assert out["status"] == "refused", out
    assert "could not read the pack 'Mu Test'" in out["why"]
    assert ran == [] and fake.keys == [] and fake.looks == 0
    assert out["launch_route"] == "direct-exe" and out["launch_caps"]["timeout"]
    assert out["direct_state"]["applied"] is None


def test_a_direct_start_with_an_unreadable_config_is_refused(monkeypatch, tmp_path, notices):
    exe = applied_install(tmp_path)
    from pipeline import mod_packs
    monkeypatch.setattr(jobs, "machine_evidence", lambda: True)
    monkeypatch.setattr(mod_packs, "config_path",
                        lambda: (_ for _ in ()).throw(SystemExit("no manager_config.json")))
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      folder=tmp_path, direct_exe=str(exe), preflight=False)
    assert out["status"] == "refused", out
    assert "could not read the Mod Manager's config" in out["why"]
    assert ran == [] and fake.keys == []
    assert out["direct_state"]["present"] is None


def test_a_direct_start_with_no_applied_pack_identity_is_refused(monkeypatch, tmp_path, notices):
    """A populated tree is not proof: two `ModData` folders cannot say which one the game reads."""
    exe = applied_install(tmp_path, datapath=None)
    (tmp_path / "game" / "ModData" / "Mu Base").mkdir()
    (tmp_path / "game" / "ModData" / "Mu Base" / "old.dat").write_bytes(b"x")
    machine_config(monkeypatch, tmp_path, "Mu Test", "Mu Base")
    (tmp_path / "CAREER-TUNE-X").write_bytes(b"x")
    fake, _ = fake_madden(start="HUB_WEEKLY")
    ran = []
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path, run=ran.append, madden_running=lambda: False,
                         manager_running=lambda: False, direct_exe=str(exe), preflight=False)
    assert out["status"] == "refused", out
    assert "cannot prove which pack is applied" in out["why"] and jobs.DATAPATH_OLD in out["why"]
    assert ran == [] and fake.keys == []
    assert out["launch_route"] == "direct-exe"


def test_a_direct_start_with_another_pack_applied_is_refused(monkeypatch, tmp_path, notices):
    exe = applied_install(tmp_path, datapath="ModData\\Mu Base")
    machine_config(monkeypatch, tmp_path, "Mu Test", "Mu Base")
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      folder=tmp_path, direct_exe=str(exe), preflight=False)
    assert out["status"] == "refused", out
    assert "'Mu Base', not 'Mu Test'" in out["why"]
    assert ran == [] and fake.keys == []


# ------------------------------------------- audit-codex P2 (M-1995): Windows paths, seat or local
def test_a_windows_form_exe_is_read_through_the_local_mapping(monkeypatch, tmp_path):
    """A Windows-form `--direct-exe` is stat-ed on `/mnt/c/...` and started as `C:\\...`.

    The pair of fake mappings is the normalisation the real `_wsl_form`/`_windows_form` do for a
    drive letter, without needing a real `C:` under pytest."""
    exe = applied_install(tmp_path)
    original_wsl, original_windows = jobs._wsl_form, jobs._windows_form
    monkeypatch.setattr(jobs, "_wsl_form", lambda path: (
        str(exe) if str(path).lower() == r"c:\games\madden27.exe" else original_wsl(path)))
    monkeypatch.setattr(jobs, "_windows_form", lambda path: (
        r"C:\Games\Madden27.exe" if str(path) == str(exe) else original_windows(path)))
    state = jobs.direct_exe_state("Mu Test", r"C:\Games\Madden27.exe",
                                  packs=applied_pack("Mu Test"))
    assert state["exists"] is True and state["local"] == str(exe)
    assert state["install"] == str(exe.parent)
    # The folder a Linux Popen enters is the WSL form; the argument cmd.exe gets is absolute and
    # in Windows form. The old code did neither (audit-codex P2).
    assert jobs.direct_exe_dir(r"C:\Games\Madden27.exe") == str(exe.parent)
    assert jobs.direct_exe_command(r"C:\Games\Madden27.exe")[4] == r"C:\Games\Madden27.exe"


def test_a_relative_exe_is_started_absolute_from_the_game_folder(monkeypatch, tmp_path):
    """The start command runs with the game's folder as cwd, so its exe must be absolute."""
    (tmp_path / "game").mkdir()
    exe = tmp_path / "game" / "Madden27.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(jobs.win, "seat_url", lambda: None)
    seen = {}

    class Alive:
        def wait(self, timeout=None):
            raise jobs.subprocess.TimeoutExpired("cmd.exe", timeout)

    def fake_popen(argv, **kwargs):
        seen.update(argv=list(argv), **kwargs)
        return Alive()

    monkeypatch.setattr(jobs.subprocess, "Popen", fake_popen)
    relative = os.path.join("game", "Madden27.exe")
    jobs._direct_exe_runner(relative)(jobs.direct_exe_command(relative))
    assert seen["cwd"] == str(tmp_path / "game")
    assert os.path.isabs(seen["argv"][4]) and seen["argv"][4].endswith("game/Madden27.exe")


def test_a_bad_windows_path_refuses_before_a_start_and_names_the_local_path(tmp_path, notices):
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      folder=tmp_path, direct_exe=r"C:\Nope\Madden27.exe",
                      packs=applied_pack("Mu Test"), preflight=False)
    assert out["status"] == "refused", out
    assert "is not on this machine" in out["why"]
    assert "/mnt/c/Nope/Madden27.exe" in out["why"]
    assert ran == [] and fake.keys == []


def test_a_failed_direct_start_names_the_exe_and_folder_not_the_manager(tmp_path, notices):
    exe = applied_install(tmp_path)
    fake, _ = fake_madden(start="MAIN_MENU")

    def boom(argv):
        raise FileNotFoundError(2, "no such file", argv[0])

    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=boom,
                      madden_running=lambda: False, manager_running=lambda: False,
                      folder=tmp_path, direct_exe=str(exe),
                      packs=applied_pack("Mu Test"), preflight=False)
    assert out["status"] == "refused", out
    assert str(exe) in out["why"] and str(exe.parent) in out["why"]
    assert "MMC Mod Manager" not in out["why"]


def test_a_leftover_manager_refusal_carries_the_route_and_caps_on_both_jobs(tmp_path, notices):
    """A refusal before `_start_madden` still says which route was asked for (audit-codex P2)."""
    exe = applied_install(tmp_path)
    state = applied_pack("Mu Test")
    fake, _ = fake_madden(start="MAIN_MENU")
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False,
                      folder=tmp_path, direct_exe=str(exe), packs=state,
                      preflight_state=dict(healthy(tmp_path), packs=state, manager=True))
    assert out["status"] == "refused" and "MMCModManager.exe is already open" in out["why"]
    assert out["launch_route"] == "direct-exe" and out["direct_exe"] == str(exe)
    assert out["launch_caps"] == {"timeout": jobs.LAUNCH_TIMEOUT, "grace": jobs.MANAGER_EXIT_GRACE,
                                 "stall": jobs.LAUNCH_STALL, "load_stall": jobs.LOAD_STALL}
    assert ran == [] and fake.keys == []
    (tmp_path / "CAREER-TUNE-X").write_bytes(b"x")
    boot_fake, _ = fake_madden(start="HUB_WEEKLY")
    boot_ran = []
    boot = jobs.boot_game(make_pilot(tmp_path, boot_fake), save="CAREER-TUNE-X",
                          watcher=lambda: False, folder=tmp_path, run=boot_ran.append,
                          madden_running=lambda: False, manager_running=lambda: False,
                          direct_exe=str(exe), packs=state,
                          preflight_state=dict(healthy(tmp_path, save="CAREER-TUNE-X"),
                                               packs=state, manager=True))
    assert boot["status"] == "refused" and "MMCModManager.exe is already open" in boot["why"]
    assert boot["launch_route"] == "direct-exe" and boot["direct_exe"] == str(exe)
    assert boot["launch_caps"]["timeout"] == jobs.LAUNCH_TIMEOUT
    assert boot_ran == [] and boot_fake.keys == []


# ----------------------------------------------- audit-codex P3 (M-1995): the config fallback
def test_the_config_is_read_when_the_logs_folder_is_absent(monkeypatch, tmp_path):
    """The Logs path names the Windows user; losing it lost a real `offlineMode` reading."""
    offline_ready(monkeypatch)
    root = tmp_path / "EA Desktop"
    root.mkdir()
    (root / "settings.json").write_text('{"offlineMode": true}\n')
    monkeypatch.setenv(jobs.EA_LOG_DIR_ENV, str(root / "Logs"))
    state = jobs.ea_offline_mode()
    assert state["value"] is True and state["source"] == "config"
    assert state["file"].endswith("settings.json")
    # And the preflight reports it (not refuses it) naming the file it read.
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, offline=state)
    assert summary["ok"] is True, summary["refusal"]
    row = {c["check"]: c for c in summary["checks"]}["ea-offline-mode"]
    assert row["answer"] == "warn" and row["file"].endswith("settings.json")


def test_a_generic_offline_flag_in_a_config_is_not_offline_mode(monkeypatch, tmp_path):
    """Only the documented config keys (`offlineMode`/`isOffline`) are this state."""
    offline_ready(monkeypatch)
    config = tmp_path / "cfg"
    config.mkdir()
    (config / "settings.json").write_text('{"offline": true}\n')
    assert jobs.ea_offline_mode(tmp_path / "no-logs", config_root=config) is None


def test_a_fresh_log_reading_beats_an_offline_config(monkeypatch, tmp_path):
    offline_ready(monkeypatch)
    logs = tmp_path / "Logs"
    logs.mkdir()
    (logs / "EADesktop.log").write_text(telemetry(False) + "\n")
    (tmp_path / "settings.json").write_text('{"offlineMode": true}\n')
    state = jobs.ea_offline_mode(logs)
    assert state["value"] is False and state["source"] == "log"


def test_the_last_marker_on_a_line_follows_the_lines_text_order():
    assert jobs.offline_marker_value('offline: true {"offline": false}',
                                     keys=jobs.EA_OFFLINE_LOG_KEYS) is False
    assert jobs.offline_marker_value('{"offline": false} offline: true',
                                     keys=jobs.EA_OFFLINE_LOG_KEYS) is True
    # A log's telemetry key is not a config's setting, and the reverse.
    assert jobs.offline_marker_value('{"offline": true}',
                                     keys=jobs.EA_OFFLINE_CONFIG_KEYS) is None
    assert jobs.offline_marker_value('offlineMode: true',
                                     keys=jobs.EA_OFFLINE_LOG_KEYS) is None


def test_no_logs_and_no_config_is_no_evidence(monkeypatch, tmp_path):
    offline_ready(monkeypatch)
    assert jobs.ea_offline_mode(tmp_path / "EA Desktop" / "Logs") is None


def test_the_exes_install_names_the_tree_unless_mu_moddata_dir_overrides_it(monkeypatch, tmp_path):
    """The proof is read from the install the exe names; `MU_MODDATA_DIR` still wins, as everywhere."""
    exe = applied_install(tmp_path)
    machine_config(monkeypatch, tmp_path, "Mu Test")
    assert jobs.direct_exe_state("Mu Test", str(exe))["applied"] is True
    other = tmp_path / "elsewhere" / "ModData"
    (other / "Mu Test").mkdir(parents=True)
    monkeypatch.setenv(jobs.MODDATA_DIR_ENV, str(other))
    empty = jobs.direct_exe_state("Mu Test", str(exe))
    assert empty["applied"] is False
    assert "holds no files" in jobs.direct_exe_refusal("Mu Test", empty)
