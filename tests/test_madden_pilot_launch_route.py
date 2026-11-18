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


def applied_pack(pack="Mu Test", files=326, present=True):
    """A pack the manager holds, with its applied `ModData` tree where the direct route needs it."""
    state = packs_with(pack, "Mu Base") if present else {
        "pack": pack, "present": False, "packs": ["Mu Base"], "selected": "Mu Base",
        "config": "/mnt/c/manager_config.json", "writes_base": False, "moddata": None}
    state["moddata"] = {"path": f"/mnt/c/ModData/{pack}", "files": files, "newest_ns": 1}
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
def test_offline_mode_on_is_refused_with_the_fix(tmp_path):
    pilot = make_pilot(tmp_path, fake_madden()[0])
    summary = run_checks(pilot, tmp_path, offline={"value": True, "source": "log",
                                                   "file": "EADesktop.log",
                                                   "evidence": "EA Desktop's own log states "
                                                               "offline mode true"})
    assert summary["ok"] is False
    assert "offline mode" in summary["refusal"]
    assert "turn EA Desktop's offline mode off (client online) and launch again" in summary["refusal"]
    row = {c["check"]: c for c in summary["checks"]}["ea-offline-mode"]
    assert row["answer"] == "refused" and row["offline_mode"] is True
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


def test_the_offline_refusal_lands_on_result_json(tmp_path, notices):
    ran = []
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test", run=ran.append,
                      madden_running=lambda: False, manager_running=lambda: False, folder=tmp_path,
                      preflight_state={"ea": EA_OK, "packs": packs_with("Mu Test"),
                                       "offline": {"value": True, "file": "EADesktop.log",
                                                   "evidence": "offline mode true"}})
    assert out["status"] == "refused" and "offline mode" in out["why"]
    assert ran == []
    saved = result_json(tmp_path)
    row = {c["check"]: c for c in saved["preflight"]["checks"]}["ea-offline-mode"]
    assert row["answer"] == "refused"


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
    fake, _ = fake_madden(start="HUB_WEEKLY")
    ran = []
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path, run=ran.append, madden_running=lambda: False,
                         manager_running=lambda: False, direct_exe=str(exe),
                         packs=applied_pack("Mu Test"),
                         preflight_state=dict(healthy(tmp_path, pack="Mu Test"),
                                              packs=applied_pack("Mu Test")))
    assert out["launch_route"] == "direct-exe", out
    assert out["command"] == jobs.direct_exe_command(str(exe)) and ran == [out["command"]]
    assert out["screen"] == "HUB_WEEKLY" and out["direct_state"]["applied"] is True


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
    assert jobs.direct_exe_dir(r"C:\Games\Madden27.exe") == r"C:\Games"
