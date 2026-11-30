"""The EA splash dismissal in the pilot's launch path (JR 2026-11-19; D38, audit-10).

The rule is: clear a **stale** helper before the start, then kill `EALaunchHelper.exe`,
`EALauncher.exe` and `EADesktop.exe` the moment `Madden27.exe` exists. Offline mode is a supported
environment, not the cause of the splash (D38; the measured cause of a queued launch was an
unanswered `This game requires permissions` dialog, M-2230).

These tests pin the audit-10 findings:
* **F1** a `--dry-run` reads and kills nothing at all;
* **F2** a missing `EADesktop` and offline mode are reported, not refused (the real preflight path);
* **F3** the clear runs after every refusal check, and "queued" is decided by the helper's age or
  M-2230's dialog — never by guessing;
* **N1** the dialog evidence is bounded (only `EADesktop.log`, only the live client, only a recent
  dialog) and never overrides a young helper;
* **N2** the set's age is its oldest PID, and any young member means in flight — never cleared;
* **F6** a failed process read never ends a launch;
* **F7** a partly successful kill keeps the PIDs that died and the stale ones, and is not an error;
* `killed` holds only names that were alive and returned a PID (audit-c1's LOW).

Everything here is synthetic: no real process is read, killed or started. The driver's own
`kill`/`run` verbs refuse inside pytest anyway, so every read and every kill is injected.
"""
import datetime
import json

import pytest

import pipeline.notify
from tools.madden_pilot import jobs
from tools.madden_pilot import win

GAME = "Madden27.exe"
HELPER = "EALaunchHelper.exe"
LAUNCHER = "EALauncher.exe"
EADESKTOP = "EADesktop.exe"
BACKGROUND = "EABackgroundService.exe"


@pytest.fixture(autouse=True)
def quiet(monkeypatch, tmp_path):
    """No board, no ntfy, no real process table or EA log: a test never touches JR's PC.

    The EA log directory is the test's own `tmp_path/ea`, so a test that needs EA's words writes
    them there (`_log`) and one that needs none leaves it empty."""
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: True)
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    monkeypatch.setattr(jobs, "ea_log_dir", lambda: tmp_path / "ea")
    monkeypatch.setenv("MU_EA_LOG_DIR", str(tmp_path / "ea"))


def _stamp(at):
    """One EA log line's `[ISO]` timestamp, to the millisecond, from a UTC datetime."""
    return at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def _dialog_line(seconds_ago, dialog_id=4, pid=None):
    """A `This game requires permissions` dialog line written `seconds_ago` from now."""
    at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=seconds_ago)
    who = f"PID: {pid} " if pid is not None else ""
    return (f"[{_stamp(at)}]\t{who}INFO (ui::ErrorDialogForward::show) Forwarding EA Desktop "
            f"error dialog to splash: dialogId=[{dialog_id}], errorCode=[0], "
            f"title=[This game requires permissions], buttons=[2]\n")


def _answer_line(seconds_ago, dialog_id=4, button=0):
    """The client's own answer to that dialog."""
    at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=seconds_ago)
    return (f"[{_stamp(at)}]\tINFO (ui::ErrorDialogForward::handleMessage) Handling splash error "
            f"dialog button response: dialogId=[{dialog_id}], buttonIndex=[{button}]\n")


def _log(tmp_path, *lines, helper=None):
    """Write `EADesktop.log` (the client's own log) and optionally the helper's, in the quiet dir."""
    root = tmp_path / "ea"
    root.mkdir(exist_ok=True)
    (root / "EADesktop.log").write_text("".join(lines))
    if helper is not None:
        (root / "EALaunchHelper.log").write_text(helper)
    return root


def table(*alive):
    """A process read: every watched name answered, `alive` ones True."""
    names = set(alive)
    return {name: name in names for name in jobs.splash_watch_names()}


def read(*alive, ages=None):
    """A rich process read for `splash_read`: alive names, a PID each, and optional ages.

    A name with no age is reported with `age_s: None` **and** `youngest_age_s: None`, and a name
    with an age carries it as both, the way `splash_read` fills them from the driver."""
    ages = ages or {}
    names = set(alive)
    return {name: {"alive": name in names, "pids": [101 + n] if name in names else [],
                   "age_s": ages.get(name), "youngest_age_s": ages.get(name)}
            for n, name in enumerate(jobs.splash_watch_names())}


def watch(alive, kills=None, keep=False, pids=(4242,)):
    """A watch whose process read is one fixed table and whose kills are recorded."""
    calls = []

    def kill(name):
        calls.append(name)
        if kills and name in kills:
            raise kills[name]
        return list(pids)

    return jobs._SplashWatch(keep=keep, processes=lambda: table(*alive), kill=kill), calls


# ------------------------------------------------------------------ what is killed, and what is not
def test_the_kill_set_is_the_two_helpers_and_the_app():
    """JR's ruling (2026-11-19): the splash owners are killed, `EADesktop.exe` included — offline
    mode is supported, so the app holds no session to protect. The service and EA's browser child
    are deliberately out of the blast radius, and every left process is named with its reason."""
    assert jobs.SPLASH_HOLDERS == (HELPER, LAUNCHER, EADESKTOP)
    assert BACKGROUND not in jobs.SPLASH_HOLDERS
    assert EADESKTOP not in jobs.SPLASH_LEFT and BACKGROUND in jobs.SPLASH_LEFT
    assert "EACefSubProcess.exe" in jobs.SPLASH_LEFT
    receipt = jobs._SplashWatch(processes=lambda: table()).receipt
    assert list(receipt["left"]) == list(jobs.SPLASH_LEFT)


def test_nothing_is_killed_before_the_game_process_exists():
    """The wait is for `Madden27.exe` itself: a poll that sees the helpers with no game does nothing,
    and a launch whose game never appears kills nothing at all."""
    w, calls = watch([HELPER, LAUNCHER, EADESKTOP])
    w.poll()
    w.poll(game_window=False)
    assert calls == []
    assert w.receipt["dismissed"] is False
    assert w.receipt["game_seen_at"] is None
    assert w.receipt["killed"] == []


def test_both_holders_and_the_app_are_killed_once_the_game_exists():
    w, calls = watch([GAME, HELPER, LAUNCHER, EADESKTOP, BACKGROUND])
    w.poll()
    assert calls == [HELPER, LAUNCHER, EADESKTOP]
    assert BACKGROUND not in calls
    assert [entry["name"] for entry in w.receipt["killed"]] == [HELPER, LAUNCHER, EADESKTOP]
    assert w.receipt["dismissed"] is True
    assert w.receipt["found"] == [HELPER, LAUNCHER, EADESKTOP, BACKGROUND]
    assert w.receipt["errors"] == []
    # The evidence is a timestamp a later run can read, not a flag someone set.
    seen = datetime.datetime.fromisoformat(w.receipt["game_seen_at"])
    dismissed = datetime.datetime.fromisoformat(w.receipt["dismissed_at"])
    assert dismissed >= seen


def test_a_name_that_was_not_alive_is_not_recorded_as_killed():
    """M-2250: `killed` holds only names that were in `found` and have at least one PID. A helper
    that was never running is asked about (the window is the only evidence if the table is
    unreadable) but is not a kill."""
    w, calls = watch([GAME, EADESKTOP], pids=())
    w.poll()
    assert calls == [EADESKTOP]                        # only what the readable table says is there
    assert w.receipt["dismissed"] is True
    assert w.receipt["found"] == [EADESKTOP]
    assert w.receipt["killed"] == []                   # no PID came back, so nothing was killed
    assert w.receipt["stale"] == [] and w.receipt["errors"] == []


def test_a_refused_kill_is_recorded_and_the_launch_carries_on():
    """An elevated helper is one the driver (or the OS) will not end. That is recorded with
    `access_denied` and the rest of the set is still attempted: the game is already up."""
    denied = win.WinError("win_agent kill failed: refusing to kill elevated (or unreadable) process "
                          "EALaunchHelper.exe pid 63088")
    w, calls = watch([GAME, HELPER, LAUNCHER, EADESKTOP], kills={HELPER: denied})
    w.poll()                                            # must not raise
    assert calls == [HELPER, LAUNCHER, EADESKTOP]
    assert w.receipt["dismissed"] is True
    assert w.receipt["killed"] == [{"name": LAUNCHER, "pids": [4242]},
                                   {"name": EADESKTOP, "pids": [4242]}]
    (error,) = w.receipt["errors"]
    assert error["name"] == HELPER and error["access_denied"] is True
    assert "elevated" in error["error"]


def test_a_partly_successful_kill_keeps_the_dead_pids_and_the_stale_ones():
    """F7: EA's short-lived `compatibility32\\EADesktop.exe` child shares the image name, so a PID
    can exit between the read and `taskkill`. The PIDs that died are kept, the stale one is named,
    and the launch does not call it an error."""
    def kill(name):
        if name == EADESKTOP:
            return {"killed": [11, 12], "stale": [13]}
        if name == HELPER:
            return {"killed": [], "stale": [14]}
        return {"killed": [15], "stale": []}

    w = jobs._SplashWatch(processes=lambda: table(GAME, HELPER, LAUNCHER, EADESKTOP), kill=kill)
    w.poll()
    entries = {entry["name"]: entry for entry in w.receipt["killed"]}
    assert entries[EADESKTOP]["pids"] == [11, 12] and entries[EADESKTOP]["stale"] == [13]
    assert entries[LAUNCHER]["pids"] == [15]
    assert entries.get(HELPER) is None                  # no PID died: it is a stale entry only
    assert w.receipt["stale"] == [{"name": HELPER, "pids": [14]}]
    assert w.receipt["errors"] == []


def test_a_kill_error_keeps_the_pids_it_already_ended():
    """A genuine failure after some PIDs died still carries those PIDs onto the error entry, so the
    receipt never loses a process that was ended (F7)."""
    class Carrying(win.WinError):
        pass

    error = Carrying("taskkill 22 failed: denied")
    error.result = {"killed": [21], "stale": [23]}
    w = jobs._SplashWatch(processes=lambda: table(GAME, HELPER),
                          kill=lambda name: (_ for _ in ()).throw(error))
    w.poll()
    (entry,) = w.receipt["errors"]
    assert entry["killed"] == [21] and entry["stale"] == [23]
    assert entry["access_denied"] is False


def test_an_access_denied_os_error_is_named_too():
    w, _ = watch([GAME, HELPER], kills={HELPER: OSError("[WinError 5] Access is denied")})
    w.poll()
    assert w.receipt["errors"][0]["access_denied"] is True


def test_a_failed_process_read_never_ends_a_launch():
    """F6: `tasklist`/the driver failing is recorded as unreadable, and the window still dismisses
    the splash. Before the guard the exception came out of the wait and failed the launch."""
    calls = []

    def boom():
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")

    w = jobs._SplashWatch(processes=boom, kill=lambda name: calls.append(name) or [1])
    w.poll(game_window=True)
    assert calls == [HELPER, LAUNCHER, EADESKTOP]
    assert w.receipt["readable"] is False and w.receipt["dismissed"] is True


def test_keep_splash_suppresses_the_kill_entirely():
    """`--keep-splash` is the escape hatch for a run that wants the splash as evidence: nothing is
    killed, and the receipt still says what was there when the game appeared."""
    w, calls = watch([GAME, HELPER, LAUNCHER], keep=True)
    w.poll()
    assert calls == []
    assert w.receipt["kept"] is True
    assert w.receipt["dismissed"] is False
    assert w.receipt["found"] == [HELPER, LAUNCHER]
    assert w.receipt["game_seen_at"] is not None


def test_an_unreadable_process_table_is_no_guess_and_no_kill_without_the_game():
    w = jobs._SplashWatch(processes=lambda: None, kill=lambda name: pytest.fail("must not kill"))
    w.poll()
    w.poll(game_window=False)
    assert w.receipt["readable"] is False and w.receipt["killed"] == []


def test_the_game_s_own_window_proves_it_where_the_process_table_cannot():
    """A window the game owns is the other reading that `Madden27.exe` exists; the holders are then
    killed blind, which is harmless when none is running (the driver answers with no PIDs)."""
    calls = []
    w = jobs._SplashWatch(processes=lambda: None, kill=lambda name: calls.append(name) or [])
    w.poll(game_window=True)
    assert calls == [HELPER, LAUNCHER, EADESKTOP]
    assert w.receipt["readable"] is False and w.receipt["dismissed"] is True
    assert w.receipt["killed"] == []                # asked, but no PID came back


# ------------------------------------------------------------------------- the dry run (F1)
def test_a_dry_run_reads_and_kills_nothing(tmp_path, monkeypatch):
    """F1 HIGH: a `--dry-run` used to send real `win.call` kills for the three EA processes, because
    the splash code read and killed outside the run's driver — and the scripted driver reports a
    `Madden27.exe` window, so the watch fired on its first poll. Now every read and kill goes through
    the run's own driver, and the receipt says the whole thing was skipped."""
    from tools.madden_pilot import __main__ as cli

    real = []

    def recorder(cmd, timeout=None):
        real.append(list(map(str, cmd)))
        if cmd and cmd[0] == "kill":
            pytest.fail(f"a dry run sent a real kill: {cmd}")
        raise AssertionError(f"unexpected real win.call {cmd}")

    monkeypatch.setattr(win, "call", recorder)
    # A machine where a stale helper is alive: a live launch would have something to clear.
    monkeypatch.setattr(jobs, "process_running", lambda names, runner=None: {
        name: name in {HELPER, EADESKTOP} for name in names})
    run_dir = tmp_path / "dry"
    rc = cli.main(["launch", "--dry-run", "--run-dir", str(run_dir)], out=lambda *a: None)
    assert rc == 0
    assert real == []                                            # no driver call at all
    result = json.loads((run_dir / "result.json").read_text())
    assert result["status"] == "ok", result
    assert result["dry_run"] is True
    assert result["splash"]["prelaunch"]["skipped"] == "dry run"
    assert result["splash"]["prelaunch"]["killed"] == []
    assert result["splash"]["dismissed"] is False
    assert result["splash"]["skipped"] == "dry run"


# --------------------------------------------------------------------- the window wait's own poll
class _Pilot:
    """The bits of a Pilot `_wait_window` uses: a driver, a clock and a stop."""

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


GAME_WINDOW = {"hwnd": 7, "title": "Madden NFL 27", "exe": GAME, "minimized": False}
SPLASH_WINDOW = {"hwnd": 9, "title": "EA Splash Screen", "exe": HELPER, "minimized": False}


def test_the_wait_kills_on_the_poll_that_sees_the_game_and_not_before():
    reads = [[HELPER], [HELPER], [GAME, HELPER]]
    calls = []

    def processes():
        alive = reads.pop(0) if len(reads) > 1 else reads[0]
        return table(*alive)

    splash = jobs._SplashWatch(processes=processes, kill=lambda name: calls.append(name) or [1])
    pilot = _Pilot([[], [SPLASH_WINDOW], [GAME_WINDOW]])
    assert jobs._wait_window(pilot, 30, splash=splash) == GAME_WINDOW
    assert calls == [HELPER]                          # only the holder that was alive
    assert splash.receipt["killed"]


def test_a_wait_whose_game_never_appears_kills_nothing(monkeypatch):
    """The launch stops with no window; the splash was never dismissed because the game never
    existed, and the receipt says exactly that."""
    calls = []
    splash = jobs._SplashWatch(processes=lambda: table(HELPER, LAUNCHER),
                               kill=lambda name: calls.append(name) or [])
    with pytest.raises(jobs.Stuck, match="no 'Madden NFL 27' window"):
        jobs._wait_window(_Pilot([[SPLASH_WINDOW]]), 6, splash=splash)
    assert calls == []
    assert splash.receipt["found"] == [] and splash.receipt["game_seen_at"] is None


# ------------------------------------------------------------------- the pre-launch clear
def _clear(monkeypatch, rich, kills=None, *args, **kwargs):
    """Run the clear against one rich process read and one recorded kill."""
    calls = []
    monkeypatch.setattr(jobs, "splash_read", lambda names=None, caller=None: rich)

    def kill(name, caller=None):
        calls.append(name)
        if kills and name in kills:
            raise kills[name]
        return {"killed": [31], "stale": []}

    monkeypatch.setattr(jobs, "kill_splash_holder", kill)
    return jobs.clear_splash_before_start(*args, **kwargs), calls


def test_a_queued_launch_clears_every_ea_process_before_the_start(monkeypatch):
    """JR 2026-11-19 and M-2230's measured fix: a helper past its own 60 s watchdog with no game is
    a launch queued behind a dead one — or behind an unanswered EA permissions dialog *inside*
    `EADesktop`. The clear then takes the two helpers **and the app** before MMC starts."""
    block, calls = _clear(monkeypatch, read(HELPER, LAUNCHER, EADESKTOP,
                                            ages={HELPER: 240, LAUNCHER: 240}))
    assert calls == [HELPER, LAUNCHER, EADESKTOP]
    assert block["found"] == [HELPER, LAUNCHER, EADESKTOP]
    assert [entry["name"] for entry in block["killed"]] == [HELPER, LAUNCHER, EADESKTOP]
    assert block["readable"] is True and block["skipped"] is None and block["queued"] is True
    assert block["helper_age_s"] == 240
    assert datetime.datetime.fromisoformat(block["at"])


def test_a_helper_younger_than_its_watchdog_is_a_launch_in_flight(monkeypatch):
    """F3: a launch already in flight looks the same — the helper is up and `Madden27.exe` has not
    spawned yet. Under its own 60 s watchdog the helper is working, so the clear kills nothing."""
    block, calls = _clear(monkeypatch, read(HELPER, EADESKTOP, ages={HELPER: 26}))
    assert calls == []
    assert block["queued"] is None
    assert "in flight" in block["skipped"]


def test_a_recent_permissions_dialog_never_overrides_a_young_helper(monkeypatch, tmp_path):
    """audit-10 N1: a dialog does not override the young-helper rule. A launch behind a real dialog
    is past its watchdog within 60 s, and the *next* launch clears it by age; killing an in-flight
    helper because a dialog is on screen is what cleared healthy launches. The receipt still records
    the dialog it saw, and the bound it used, so the decision is auditable."""
    _log(tmp_path, _dialog_line(2))                      # 2 s old: inside the bound, still no kill
    block, calls = _clear(monkeypatch, read(HELPER, EADESKTOP, ages={HELPER: 4}))
    assert calls == []
    assert block["queued"] is None and "in flight" in block["skipped"]
    assert block["dialog"]["unanswered"] is True and block["dialog"]["dialog_id"] == "4"
    assert datetime.datetime.fromisoformat(block["dialog"]["at"]).tzinfo is not None
    assert datetime.datetime.fromisoformat(block["dialog_not_before"])


def test_a_dialog_from_hours_ago_cannot_justify_a_kill(monkeypatch, tmp_path):
    """audit-10 N1: this morning's dialogId 4 is still in EA's log, and it used to make a helper of
    unreadable age look queued. The dialog is bounded in time now, so a three-hour-old line is no
    evidence at all and nothing is cleared."""
    _log(tmp_path, _dialog_line(3 * 3600))
    block, calls = _clear(monkeypatch, read(HELPER, EADESKTOP))
    assert calls == []
    assert block["dialog"] is None and block["queued"] is None
    assert "may be in flight" in block["skipped"]


def test_a_recent_dialog_still_decides_when_the_helper_s_age_cannot_be_read(monkeypatch, tmp_path):
    """M-2230's other measured queued state, kept: with no readable age, a **recent** unanswered
    dialog from the client's own log is the evidence that the launch is queued."""
    _log(tmp_path, _dialog_line(30))
    block, calls = _clear(monkeypatch, read(HELPER, EADESKTOP))
    assert calls == [HELPER, EADESKTOP]
    assert block["queued"] is True and block["dialog"]["unanswered"] is True


def test_a_dialog_in_the_helper_s_log_is_not_evidence(monkeypatch, tmp_path):
    """audit-10 N1: `EALaunchHelper.log` records every dialog it shows and never the answer, so a
    dialog read from it always looks unanswered. Only `EADesktop.log` is read now; a helper log
    holding the only dialog line is not evidence, and nothing is cleared."""
    logs = tmp_path / "ea"
    logs.mkdir()
    (logs / "EALaunchHelper.log").write_text(_dialog_line(5) + _dialog_line(3))
    assert jobs.ea_permissions_dialog() is None
    block, calls = _clear(monkeypatch, read(HELPER, EADESKTOP))
    assert calls == [] and block["dialog"] is None


def test_an_answered_dialog_is_not_evidence(monkeypatch, tmp_path):
    """The client's own `buttonIndex` answer closes the dialog: an answered one is not a queued
    launch, whichever log was written last."""
    _log(tmp_path, _dialog_line(20) + _answer_line(18), helper=_dialog_line(19))
    assert jobs.ea_permissions_dialog()["unanswered"] is False
    block, calls = _clear(monkeypatch, read(HELPER, EADESKTOP))
    assert calls == [] and "may be in flight" in block["skipped"]


def test_a_dialog_from_another_ea_desktop_instance_is_not_evidence(monkeypatch, tmp_path):
    """The dialog must come from the live `EADesktop.exe` (audit-10 N1): a line raised by a client
    instance that has since restarted says nothing about the one receiving MMC's launch."""
    _log(tmp_path, _dialog_line(20, pid=111))
    rich = read(HELPER, EADESKTOP)
    rich[EADESKTOP]["pids"] = [999]
    block, calls = _clear(monkeypatch, rich)
    assert calls == [] and block["dialog"] is None


def test_a_set_with_a_young_helper_beside_a_stale_launcher_is_not_cleared(monkeypatch):
    """audit-10 N2: 5 s `EALaunchHelper.exe` beside a 600 s `EALauncher.exe`. The set's age is its
    oldest member (600 s), but a member is in flight, so nothing is cleared. Before the fix the
    youngest age was read as the oldest, and all three processes were killed."""
    rich = read(HELPER, LAUNCHER, EADESKTOP,
                ages={HELPER: 5, LAUNCHER: 600})
    rich[HELPER]["youngest_age_s"] = 5
    rich[LAUNCHER]["youngest_age_s"] = 600
    block, calls = _clear(monkeypatch, rich)
    assert calls == []
    assert block["helper_age_s"] == 600 and block["youngest_age_s"] == 5
    assert block["queued"] is None and "in flight" in block["skipped"]


def test_a_machine_that_cannot_age_the_helper_does_not_guess(monkeypatch):
    """No age and no dialog line means no evidence that anything is queued: the clear records that
    and leaves the helpers alone rather than killing a launch that may be in flight."""
    block, calls = _clear(monkeypatch, read(HELPER, EADESKTOP))
    assert calls == []
    assert "may be in flight" in block["skipped"]


def test_a_healthy_app_is_left_for_mmc_when_nothing_is_queued(monkeypatch):
    """Nothing stale means nothing queued: the app is what receives MMC's launch and is not killed
    before it is needed. The receipt says why it did nothing."""
    block, calls = _clear(monkeypatch, read(EADESKTOP))
    assert calls == []
    assert block["found"] == [EADESKTOP] and block["killed"] == [] and block["errors"] == []
    assert "left to receive MMC's launch" in block["skipped"]


def test_the_pre_launch_clear_leaves_a_running_game_and_its_helper_alone(monkeypatch):
    block, calls = _clear(monkeypatch, read(GAME, HELPER, EADESKTOP, ages={HELPER: 600}))
    assert calls == []
    assert "already running" in block["skipped"]
    assert block["killed"] == []


def test_another_launch_in_flight_is_never_cleared(monkeypatch):
    """F3: `MMCModManager.exe` open means another launch is handing off right now. The clear leaves
    every EA process alone (the manager-open refusal stops this run before it anyway)."""
    block, calls = _clear(monkeypatch,
                          read(HELPER, EADESKTOP, "MMCModManager.exe", ages={HELPER: 300}))
    assert calls == []
    assert "in flight" in block["skipped"]


def test_keep_splash_suppresses_the_pre_launch_clear_too(monkeypatch):
    block, calls = _clear(monkeypatch, read(HELPER, EADESKTOP, ages={HELPER: 300}),
                          None, True)
    assert calls == []
    assert block["kept"] is True and block["found"] == [HELPER, EADESKTOP]


def test_a_refused_pre_launch_kill_is_recorded_and_the_start_carries_on(monkeypatch):
    calls = []

    def kill(name, caller=None):
        calls.append(name)
        raise win.WinError(f"refusing to kill elevated (or unreadable) process {name} pid 9")

    monkeypatch.setattr(jobs, "splash_read",
                        lambda names=None, caller=None: read(HELPER, LAUNCHER,
                                                             ages={HELPER: 300, LAUNCHER: 300}))
    monkeypatch.setattr(jobs, "kill_splash_holder", kill)
    block = jobs.clear_splash_before_start()          # must not raise
    assert block["killed"] == []
    assert [(e["name"], e["access_denied"]) for e in block["errors"]] == [
        (HELPER, True), (LAUNCHER, True)]
    assert block["uncleared"] == [HELPER, LAUNCHER]


def test_an_unreadable_machine_clears_nothing(monkeypatch):
    monkeypatch.setattr(jobs, "splash_read", lambda names=None, caller=None: None)
    monkeypatch.setattr(jobs, "kill_splash_holder", lambda name, caller=None: pytest.fail("must not kill"))
    block = jobs.clear_splash_before_start()
    assert block["readable"] is False and block["killed"] == [] and block["found"] == []


def test_the_dialog_reader_reads_ea_s_own_log(tmp_path):
    """The evidence F3 uses is EA's own words: the last `This game requires permissions` dialog is
    unanswered until a later `buttonIndex` for the same `dialogId` appears."""
    log = tmp_path / "EADesktop.log"
    log.write_text(
        "[2026-11-19T20:42:26.539Z] INFO (ui::ErrorDialogForward::show) Forwarding EA Desktop "
        "error dialog to splash: dialogId=[3], errorCode=[0], title=[This game requires permissions], "
        "buttons=[2]\n"
        "[2026-11-19T20:42:27.996Z] INFO (ui::ErrorDialogForward::handleMessage) Handling splash "
        "error dialog button response: dialogId=[3], buttonIndex=[1]\n"
        "[2026-11-19T20:42:34.437Z] INFO (ui::ErrorDialogForward::show) Forwarding EA Desktop "
        "error dialog to splash: dialogId=[4], errorCode=[0], title=[This game requires permissions], "
        "buttons=[2]\n")
    found = jobs.ea_permissions_dialog(tmp_path)
    assert found["dialog_id"] == "4" and found["unanswered"] is True
    with log.open("a") as handle:
        handle.write("[2026-11-19T20:44:00.000Z] INFO (ui::ErrorDialogForward::handleMessage) "
                     "Handling splash error dialog button response: dialogId=[4], buttonIndex=[0]\n")
    assert jobs.ea_permissions_dialog(tmp_path)["unanswered"] is False


# -------------------------------------------------------------------------- the jobs' receipts
def _launch(tmp_path, monkeypatch, keep_splash=False):
    """`jobs.launch` against the scripted fake, with the process read and the kill injected."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    reads = [read(HELPER, LAUNCHER, EADESKTOP, ages={HELPER: 300, LAUNCHER: 300}),
             read(GAME, HELPER, LAUNCHER, EADESKTOP)]
    monkeypatch.setattr(jobs, "splash_read",
                        lambda names=None, caller=None: reads.pop(0) if len(reads) > 1 else reads[0])
    killed = []
    monkeypatch.setattr(jobs, "kill_splash_holder",
                        lambda name, caller=None: killed.append(name) or {"killed": [77], "stale": []})
    fake, _ = fake_madden()
    run_dir = tmp_path / ("keep" if keep_splash else "kill")
    out = jobs.launch(
        make_pilot(run_dir, fake), pack="Mu Test",
        run=lambda argv: None, madden_running=lambda: False, manager_running=lambda: False,
        process_identity=lambda: None, fingerprint=lambda pack: {"pack": pack},
        preflight=False, keep_splash=keep_splash,
    )
    return out, killed, run_dir


def test_the_launch_receipt_carries_the_found_and_killed_lists(tmp_path, monkeypatch):
    out, killed, _ = _launch(tmp_path, monkeypatch)
    assert out["status"] == "ok", out
    assert killed == [HELPER, LAUNCHER, EADESKTOP, HELPER, LAUNCHER, EADESKTOP]
    block = out["splash"]
    assert block["dismissed"] is True and block["kept"] is False
    assert block["found"] == [HELPER, LAUNCHER, EADESKTOP]
    assert block["killed"] == [{"name": name, "pids": [77]}
                               for name in (HELPER, LAUNCHER, EADESKTOP)]
    assert block["prelaunch"]["queued"] is True
    assert BACKGROUND in block["left"]
    assert block["errors"] == []
    assert datetime.datetime.fromisoformat(block["game_seen_at"])


def test_keep_splash_reaches_the_launch_and_kills_nothing(tmp_path, monkeypatch):
    out, killed, _ = _launch(tmp_path, monkeypatch, keep_splash=True)
    assert out["status"] == "ok", out
    assert killed == []
    assert out["splash"]["kept"] is True and out["splash"]["killed"] == []
    assert out["splash"]["found"] == [HELPER, LAUNCHER, EADESKTOP]


def test_a_refused_kill_never_turns_a_good_launch_into_a_failed_one(tmp_path, monkeypatch):
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    monkeypatch.setattr(jobs, "splash_read",
                        lambda names=None, caller=None: read(GAME, HELPER, LAUNCHER, EADESKTOP))

    def refuse(name, caller=None):
        raise OSError("[WinError 5] Access is denied")

    monkeypatch.setattr(jobs, "kill_splash_holder", refuse)
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=False)
    assert out["status"] == "ok", out
    assert out["screen"]                       # the launch still reached a menu
    assert [(e["name"], e["access_denied"]) for e in out["splash"]["errors"]] == [
        (HELPER, True), (LAUNCHER, True), (EADESKTOP, True)]
    assert out["splash"]["dismissed"] is True


# --------------------------------------------------------------------------------------- F3 order
def _launch_state(**extra):
    state = {"madden": False, "manager": False, "packs": {"pack": "Mu Test", "present": True},
             "ea": {"process": True, "window": "EA", "critical_offline": False, "log": None},
             "session": {"signed_in": True}, "offline": False,
             "helper": {"running": False, "madden": False}}
    state.update(extra)
    return state


def _would_kill(monkeypatch):
    """A machine with a stale helper and a kill recorder: a clear would send a real `win.call` kill."""
    kills = []

    def call(cmd, timeout=None):
        if cmd and cmd[0] == "kill":
            kills.append(cmd[2])
            return {"ok": True, "killed": [1]}
        raise AssertionError(f"unexpected win.call {cmd}")

    monkeypatch.setattr(win, "call", call)
    monkeypatch.setattr(jobs, "process_running", lambda names, runner=None: {
        name: name in {HELPER, EADESKTOP} for name in names})
    return kills


def test_a_preflight_refusal_kills_nothing(tmp_path, monkeypatch):
    """F3: the clear used to fire before every refusal, so a run that then refused had already
    killed every EA process. It now runs in `_start_madden`, after the preflight."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    kills = _would_kill(monkeypatch)
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=True,
                      preflight_state=_launch_state(packs={"pack": "Mu Test", "present": False}))
    assert out["status"] == "refused", out
    assert kills == []
    assert out["splash"] is None


def test_an_open_manager_refuses_before_the_clear(tmp_path, monkeypatch):
    """F3: another launch in flight (`MMCModManager.exe` open) is refused by `_start_madden` before
    the clear, so its EA processes are untouched."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    kills = _would_kill(monkeypatch)
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: True, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=False)
    assert out["status"] == "refused", out
    assert "MMCModManager.exe is already open" in out["why"]
    assert kills == []


def test_a_missing_save_refuses_before_the_clear(tmp_path, monkeypatch):
    """F3 on boot-game: the save-missing refusal comes before `_start_madden`, so nothing is
    killed first."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    kills = _would_kill(monkeypatch)
    saved = tmp_path / "saves"
    saved.mkdir()
    out = jobs.boot_game(make_pilot(tmp_path / "run", fake_madden()[0]), save="CAREER-TUNE-X",
                         watcher=lambda: False, folder=saved, madden_running=lambda: False,
                         manager_running=lambda: False, preflight=True,
                         preflight_state=_launch_state())
    assert out["status"] == "refused", out
    assert "no save CAREER-TUNE-X" in out["why"]
    assert kills == []


def test_the_launch_clears_after_the_preflight_and_dismisses_after_the_start(tmp_path, monkeypatch):
    """The two halves in one run: the stale helper is cleared after the preflight passes (no game
    yet), then the dismissal kills the three once the game exists. Both are on `result.json`."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    reads = [read(HELPER, LAUNCHER, EADESKTOP, ages={HELPER: 300, LAUNCHER: 300}),
             read(GAME, HELPER, LAUNCHER, EADESKTOP)]
    monkeypatch.setattr(jobs, "splash_read",
                        lambda names=None, caller=None: reads.pop(0) if len(reads) > 1 else reads[0])
    killed = []
    monkeypatch.setattr(jobs, "kill_splash_holder",
                        lambda name, caller=None: killed.append(name) or {"killed": [5], "stale": []})
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=True,
                      preflight_state=_launch_state())
    assert out["status"] == "ok", out
    assert killed[:3] == [HELPER, LAUNCHER, EADESKTOP]   # the pre-launch clear, in order
    assert killed[-3:] == [HELPER, LAUNCHER, EADESKTOP]  # then the dismissal
    pre = out["splash"]["prelaunch"]
    assert pre["found"] == [HELPER, LAUNCHER, EADESKTOP] and pre["skipped"] is None
    assert [entry["name"] for entry in pre["killed"]] == [HELPER, LAUNCHER, EADESKTOP]
    assert out["splash"]["dismissed"] is True


def test_a_helper_the_clear_cannot_end_is_refused_before_the_start(tmp_path, monkeypatch):
    """The one post-clear refusal: an elevated helper survives, so the hand-off would land behind it
    again. The refusal carries the clear's receipt, so the kills that did happen are recorded (F4)."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    monkeypatch.setattr(jobs, "splash_read",
                        lambda names=None, caller=None: read(HELPER, EADESKTOP, ages={HELPER: 300}))

    def kill(name, caller=None):
        if name == HELPER:
            raise win.WinError("refusing to kill elevated process EALaunchHelper.exe")
        return {"killed": [9], "stale": []}

    monkeypatch.setattr(jobs, "kill_splash_holder", kill)
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=False)
    assert out["status"] == "refused", out
    assert "could not end it" in out["why"]
    assert out["splash"]["prelaunch"]["killed"] == [{"name": EADESKTOP, "pids": [9]}]
    assert out["splash"]["prelaunch"]["uncleared"] == [HELPER]


def test_a_launch_refused_before_the_wait_says_the_offline_press_was_not_polled(tmp_path, monkeypatch):
    """M-3141 LOW-1: an unpolled `offline_continue` used to read `skipped: None`, which everywhere
    else means "a press was attempted". A launch that refuses before the window wait (here the
    elevated helper the clear cannot end) must say the press was never polled."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    monkeypatch.setattr(jobs, "splash_read",
                        lambda names=None, caller=None: read(HELPER, EADESKTOP, ages={HELPER: 300}))

    def kill(name, caller=None):
        if name == HELPER:
            raise win.WinError("refusing to kill elevated process EALaunchHelper.exe")
        return {"killed": [9], "stale": []}

    monkeypatch.setattr(jobs, "kill_splash_holder", kill)
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=False)
    assert out["status"] == "refused", out
    offline = out["splash"]["offline_continue"]
    assert offline["skipped"] == "not polled", offline
    assert offline["attempts"] == [] and offline["clicked"] is False


# ---------------------------------------------------------------------------- preflight (F2)
@pytest.mark.parametrize("state", [
    {"process": False, "window": None, "critical_offline": None, "log": None},        # never started
    {"process": False, "window": "", "critical_offline": False,                        # killed by the rule
     "log": "EADesktop.log"},
])
def test_the_real_preflight_allows_a_missing_ea_desktop(tmp_path, monkeypatch, state):
    """F2, the live cycle 2: the dismissal kills EADesktop, and the next launch used to refuse in
    4 s at the pilot's own `ea-client` row. Under D38 an app this rule killed is expected — MMC's
    hand-off restarts it (measured 21:02:01), including from no EA process at all in cycle 2b — so
    the row reports `warn` and the launch proceeds whether the app was killed or never started."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=True,
                      preflight_state=_launch_state(ea=state))
    assert out["status"] == "ok", out
    rows = {row["check"]: row for row in out["preflight"]["checks"]}
    assert rows["ea-client"]["answer"] == "warn"
    assert "dismissed app is expected" in rows["ea-client"]["note"]
    assert out["preflight"]["ok"] is True


def test_the_real_preflight_reports_offline_mode_instead_of_refusing(tmp_path, monkeypatch):
    """D38: offline mode is a supported environment. The row reports the state, and the splash is
    dismissed once the game exists, so the launch proceeds."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=True,
                      preflight_state=_launch_state(
                          offline={"value": True, "evidence": '"offline": true',
                                   "file": "EADesktop.log"}))
    assert out["status"] == "ok", out
    rows = {row["check"]: row for row in out["preflight"]["checks"]}
    assert rows["ea-offline-mode"]["answer"] == "warn"
    assert "supported" in rows["ea-offline-mode"]["note"]
    assert out["preflight"]["ok"] is True


def test_a_stale_helper_is_reported_then_cleared_not_refused(tmp_path, monkeypatch):
    """The `ea-helper` row no longer refuses (the clear does the work): it reports the helper, and
    the clear kills it in the same run."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    monkeypatch.setattr(jobs, "splash_read",
                        lambda names=None, caller=None: read(HELPER, ages={HELPER: 300}))
    killed = []
    monkeypatch.setattr(jobs, "kill_splash_holder",
                        lambda name, caller=None: killed.append(name) or {"killed": [3]})
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=True,
                      preflight_state=_launch_state(helper={"running": True, "madden": False}))
    assert out["status"] == "ok", out
    rows = {row["check"]: row for row in out["preflight"]["checks"]}
    assert rows["ea-helper"]["answer"] == "warn"
    assert killed[0] == HELPER


# ----------------------------------------------------------------------- MENU_SCREENS (M-2246)
def test_a_launch_that_lands_on_the_main_menu_rail_is_a_success(tmp_path, monkeypatch):
    """Both healthy live launches on 2026-11-19 reported `stopped` because `MENU_SCREENS` omitted
    `MAIN_MENU_RAIL`, which the vanilla pack's main menu reads as. A launch that lands on it is a
    success (M-2246/M-2247)."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    assert "MAIN_MENU_RAIL" in jobs.MENU_SCREENS
    monkeypatch.setattr(jobs, "splash_read", lambda names=None, caller=None: read())
    out = jobs.launch(make_pilot(tmp_path, fake_madden(start="MAIN_MENU_RAIL")[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=False)
    assert out["status"] == "ok", out
    assert out["screen"] == "MAIN_MENU_RAIL"


# ------------------------------------------------------------------------------------ the CLI
def test_both_launching_subcommands_take_keep_splash_and_others_do_not():
    from tools.madden_pilot.__main__ import build_parser

    parser = build_parser()

    def takes(job):
        sub = next(a for a in parser._actions if getattr(a, "choices", None) and job in a.choices)
        return "--keep-splash" in sub.choices[job]._option_string_actions

    assert takes("launch") and takes("boot-game")
    assert not takes("sim-season") and not takes("advance") and not takes("watch-game")


# --------------------------------------------------- the offline splash's own button (JR 2026-11-29)
# PC-2 runs Madden behind a firewall around EA's processes, so the splash offers
# `Continue with local data` and nothing starts until it is pressed. The press cannot be a key (the
# guarded path refuses a window whose owner is not `Madden27.exe`), so the launch's own window wait
# asks the driver to click the words it OCRs — bounded, recorded, and never on a window it may not
# press.

def _screen_click(**over):
    """A `win_agent click --screen` receipt as the driver returns it: the root it proved, the pair
    it pressed, and the post-click recapture (M-2953 H1/M2)."""
    out = {"ok": True, "clicked": [1280, 900], "route": "screen", "phrase": jobs.OFFLINE_CONTINUE_PHRASE,
           "anchors": ["Unable to connect"], "matched": "tail", "box": [1200, 880, 160, 40],
           "anchor_px": 25, "hwnd": 41, "root_title": "EA Splash Screen",
           "exe": r"C:\Program Files\EA Games\EALaunchHelper.exe", "pid": 404,
           "post_click": {"phrase_still_reads": False, "window": {"hwnd": 41}},
           "window": {"title": "EA Splash Screen"}}
    out.update(over)
    return out


def test_the_offline_button_is_pressed_and_the_receipt_says_where():
    clicks = []

    def click():
        clicks.append(1)
        return _screen_click()

    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW], click=click, clock=lambda: 100.0)
    off.poll()
    assert len(clicks) == 1
    assert off.receipt["clicked"] is True
    assert off.receipt["phrase"] == "Continue with local data"
    assert off.receipt["attempts"][0]["clicked"] == [1280, 900]
    assert off.receipt["attempts"][0]["window"] == "EA Splash Screen"
    # M2: the receipt can show where the click landed, not only its coordinates.
    assert off.receipt["hwnd"] == 41 and off.receipt["root_title"] == "EA Splash Screen"
    assert off.receipt["exe"].endswith("EALaunchHelper.exe") and off.receipt["pid"] == 404
    assert off.receipt["route"] == "screen" and off.receipt["anchors"] == ["Unable to connect"]
    assert off.receipt["matched"] == "tail" and off.receipt["anchor_px"] == 25
    assert off.receipt["box"] == [1200, 880, 160, 40]
    assert off.receipt["skipped"] is None            # never "skipped" beside a press


def test_a_pressed_splash_is_not_pressed_again():
    clicks = []
    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW],
                                click=lambda: clicks.append(1) or _screen_click(),
                                clock=lambda: 100.0)
    off.poll()
    off.poll()
    off.poll()
    assert len(clicks) == 1
    assert off.receipt["clicked"] is True


def test_no_press_once_the_game_window_is_up():
    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW],
                                click=lambda: pytest.fail("the game is up: nothing to press"))
    off.poll(game_window=True)
    assert off.receipt["attempts"] == []
    assert off.receipt["clicked"] is False


def test_keep_splash_and_a_dry_run_press_nothing():
    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW],
                                click=lambda: pytest.fail("must not click"), keep=True)
    off.poll()
    assert off.receipt["skipped"] == "--keep-splash"
    dry = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW],
                                click=lambda: pytest.fail("must not click"), dry_run=True)
    dry.poll()
    assert dry.receipt["skipped"] == "dry run"
    assert dry.receipt["attempts"] == []


def test_a_refused_click_is_recorded_and_never_ends_the_launch():
    def boom():
        raise RuntimeError("SendInput failed for the click at (1280, 900)")

    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW], click=boom, clock=lambda: 100.0)
    off.poll()                                   # must not raise
    assert off.receipt["attempts"][0]["clicked"] is None
    assert off.receipt["attempts"][0]["error"]
    assert off.receipt["errors"]
    assert off.receipt["clicked"] is False


def test_a_splash_that_does_not_move_is_pressed_only_so_often():
    now = [0.0]
    clicks = []
    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW],
                                click=lambda: clicks.append(1) or {"clicked": None},
                                clock=lambda: now[0])
    off.poll()
    now[0] = jobs.OFFLINE_CLICK_GAP_S / 2        # too soon: no second press yet
    off.poll()
    assert len(clicks) == 1
    now[0] = jobs.OFFLINE_CLICK_GAP_S + 1        # spaced out: the next press lands
    off.poll()
    assert len(clicks) == 2
    for _ in range(10):                          # and the whole thing is bounded
        now[0] += jobs.OFFLINE_CLICK_GAP_S + 1
        off.poll()
    assert len(clicks) == jobs.OFFLINE_CLICK_ATTEMPTS
    assert off.receipt["clicked"] is False


def test_the_retry_bound_is_the_build_pc2_uses():
    """MED-1 on `64c08699`: the bound dropped from `98a905d6`'s 6 attempts 20 s apart to 3 × 12 s, and
    PC-2 measured the dialog taking about 40 s to draw — an attempt is spent while the splash window
    exists but the phrase has not drawn yet, so 3 × 12 s gave up before the button could appear."""
    assert jobs.OFFLINE_CLICK_ATTEMPTS == 6
    assert jobs.OFFLINE_CLICK_GAP_S == 20.0
    # 6 × 20 s outlasts the measured ~40 s draw with room to retry a press that took nothing
    assert jobs.OFFLINE_CLICK_ATTEMPTS * jobs.OFFLINE_CLICK_GAP_S >= 40.0



def test_no_splash_on_screen_means_no_press():
    off = jobs._OfflineContinue(windows=lambda: [], click=lambda: pytest.fail("must not click"))
    off.poll()
    assert off.receipt["skipped"] == "no offline splash"


# --------------------------------------------------- off by default, and an outcome, not coordinates
def test_the_offline_press_is_off_until_a_pc2_box_opts_in(monkeypatch):
    """M-2953 H2: with the opt-in unset nothing is read or clicked, and the receipt says why. The
    parent built this for every launch, so on PC-1 a phrase in a terminal was enough to press."""
    monkeypatch.delenv(jobs.OFFLINE_CONTINUE_ENV, raising=False)
    off = jobs._OfflineContinue(enabled=False, skipped_why="MU_PILOT_OFFLINE_CONTINUE is not 1",
                                windows=lambda: pytest.fail("must not read windows"),
                                click=lambda: pytest.fail("must not click"))
    off.poll()
    assert off.receipt["skipped"] == "not enabled"
    assert off.receipt["skipped_why"] == "MU_PILOT_OFFLINE_CONTINUE is not 1"
    assert off.receipt["attempts"] == [] and off.receipt["clicked"] is False


def test_the_optin_needs_both_the_env_and_pc2(monkeypatch):
    """M-2953 H2: an explicit env value **and** `MU_BOX=pc2`; either alone is a refusal."""
    monkeypatch.delenv(jobs.OFFLINE_CONTINUE_ENV, raising=False)
    monkeypatch.delenv("MU_BOX", raising=False)
    assert jobs.offline_continue_optin(box="") == (False, "MU_PILOT_OFFLINE_CONTINUE is not 1")
    monkeypatch.setenv(jobs.OFFLINE_CONTINUE_ENV, "1")
    assert jobs.offline_continue_optin(box="") == (False, "this box is unset, not pc2")
    assert jobs.offline_continue_optin(box="pc1") == (False, "this box is pc1, not pc2")
    assert jobs.offline_continue_optin(box="PC2") == (True, None)
    monkeypatch.setenv("MU_BOX", "pc2")
    assert jobs.offline_continue_optin() == (True, None)
    monkeypatch.setenv(jobs.OFFLINE_CONTINUE_ENV, "0")
    assert jobs.offline_continue_optin() == (False, "MU_PILOT_OFFLINE_CONTINUE is not 1")


def test_the_optin_reads_the_pilot_env_helper_not_only_os_environ(monkeypatch):
    """LOW-2 on `64c08699`: `PC2_RUNBOOK.md` §7 says the two lines may sit in `.env`, but the opt-in
    read `os.environ` alone, so a `.env` box silently stayed disabled. Both keys now go through the
    pilot's `env()` helper (environment first, then the project `.env`)."""
    monkeypatch.delenv(jobs.OFFLINE_CONTINUE_ENV, raising=False)
    monkeypatch.delenv("MU_BOX", raising=False)
    real_env = jobs.env
    dotenv = {"MU_PILOT_OFFLINE_CONTINUE": "1", "MU_BOX": "pc2"}
    monkeypatch.setattr(jobs, "env", lambda key, default=None: dotenv.get(key, default))
    assert jobs.offline_continue_optin() == (True, None)
    # the environment still wins over the file, and a PC-1 line keeps the press off (the real helper)
    monkeypatch.setattr(jobs, "env", real_env)
    monkeypatch.setenv(jobs.OFFLINE_CONTINUE_ENV, "1")
    monkeypatch.setenv("MU_BOX", "pc1")
    assert jobs.offline_continue_optin() == (False, "this box is pc1, not pc2")



def test_a_press_that_leaves_the_phrase_reading_is_not_a_click():
    """M-2953 M2: the coordinates are not the outcome. A press whose recapture still shows the
    phrase is recorded (`confirmed: False`) and retried after the gap, never `clicked: True`."""
    now = [0.0]
    clicks = []
    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW],
                                click=lambda: clicks.append(1) or _screen_click(
                                    post_click={"phrase_still_reads": True, "window": {}}),
                                clock=lambda: now[0])
    off.poll()
    assert off.receipt["clicked"] is False
    assert off.receipt["attempts"][0]["clicked"] == [1280, 900]
    assert off.receipt["attempts"][0]["confirmed"] is False
    now[0] = jobs.OFFLINE_CLICK_GAP_S + 1
    off.poll()
    assert len(clicks) == 2


def test_an_unreadable_recapture_proves_nothing():
    """A post-click read that failed (`None`) is unproven, so the receipt does not claim a click."""
    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW],
                                click=lambda: _screen_click(post_click=None),
                                clock=lambda: 10.0)
    off.poll()
    assert off.receipt["attempts"][0]["clicked"] == [1280, 900]
    assert off.receipt["clicked"] is False


def test_skipped_is_cleared_as_soon_as_a_press_is_attempted():
    """M-2953 M2: one receipt can never say both "no offline splash" and "clicked". The `skipped`
    sentence from an earlier poll is cleared on the poll that presses."""
    now = [0.0]
    windows = [[]]

    def read():
        return windows.pop(0) if windows else [SPLASH_WINDOW]

    off = jobs._OfflineContinue(windows=read, click=lambda: _screen_click(), clock=lambda: now[0])
    off.poll()
    assert off.receipt["skipped"] == "no offline splash"
    now[0] = 30.0
    off.poll()
    assert off.receipt["skipped"] is None
    assert off.receipt["clicked"] is True and off.receipt["attempts"]


# ------------------------------------------------------- the launch's own receipt (M-2953 M3/H2)
class _SplashDriver:
    """A scripted driver that answers the splash's own reads and the click, and delegates the rest."""

    def __init__(self, fake):
        self.fake = fake
        self.splash = [dict(SPLASH_WINDOW)]
        self.click_argv = []
        self.receipt = _screen_click()
        self.polls = 0

    def call(self, cmd):
        argv = [str(part) for part in cmd]
        if argv[0] == "windows":
            if len(argv) > 2 and argv[2] == jobs.OFFLINE_SPLASH_TITLE:
                return {"ok": True, "windows": list(self.splash)}
            self.polls += 1
            if self.polls <= 2:
                return {"ok": True, "windows": []}      # the game has not started yet
        if argv[0] == "click":
            self.click_argv.append(argv)
            self.splash = []                      # the dialog is gone after the press
            return dict(self.receipt)
        return self.fake.call(cmd)


def _launch_through(tmp_path, monkeypatch, driver):
    """A launch on a scripted driver, with the process probes injected (nothing real is read)."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    monkeypatch.setattr(jobs, "splash_read", lambda names=None, caller=None: read())
    monkeypatch.setattr(jobs, "kill_splash_holder",
                        lambda name, caller=None: {"killed": [77], "stale": []})
    fake, _ = fake_madden(start="MAIN_MENU")
    driver.fake = fake
    pilot = make_pilot(tmp_path, fake)
    pilot.driver = driver
    return jobs.launch(pilot, pack="Mu Test", run=lambda argv: None,
                       madden_running=lambda: False, manager_running=lambda: False,
                       process_identity=lambda: None, fingerprint=lambda pack: {"pack": pack},
                       preflight=False)


def test_an_unset_optin_sends_no_click_argv_and_says_why(tmp_path, monkeypatch):
    """H2 at the launch: a splash window is listed, the env is unset, and no `click` argv is sent."""
    monkeypatch.delenv(jobs.OFFLINE_CONTINUE_ENV, raising=False)
    monkeypatch.delenv("MU_BOX", raising=False)
    driver = _SplashDriver(None)
    out = _launch_through(tmp_path, monkeypatch, driver)
    assert out["status"] == "ok", out
    assert driver.click_argv == []
    block = out["splash"]["offline_continue"]
    assert block["skipped"] == "not enabled"
    assert block["attempts"] == [] and block["clicked"] is False


def test_a_pc1_box_with_the_env_set_still_sends_no_click(tmp_path, monkeypatch):
    """H2: the env alone is not enough; `MU_BOX=pc1` refuses with its own reason."""
    monkeypatch.setenv(jobs.OFFLINE_CONTINUE_ENV, "1")
    monkeypatch.setenv("MU_BOX", "pc1")
    driver = _SplashDriver(None)
    out = _launch_through(tmp_path, monkeypatch, driver)
    assert out["status"] == "ok", out
    assert driver.click_argv == []
    assert out["splash"]["offline_continue"]["skipped"] == "not enabled"
    assert "pc1" in out["splash"]["offline_continue"]["skipped_why"]


def test_the_start_madden_receipt_carries_the_click_fields(tmp_path, monkeypatch):
    """M2/M3: the launch merges the driver's own click receipt into `splash.offline_continue`, with
    the root and the pair, and never records `skipped` beside a press."""
    monkeypatch.setenv(jobs.OFFLINE_CONTINUE_ENV, "1")
    monkeypatch.setenv("MU_BOX", "pc2")
    driver = _SplashDriver(None)
    out = _launch_through(tmp_path, monkeypatch, driver)
    assert out["status"] == "ok", out
    assert len(driver.click_argv) == 1
    argv = driver.click_argv[0]
    assert argv[:2] == ["click", "--screen"] and jobs.OFFLINE_CONTINUE_PHRASE in argv
    for anchor in jobs.OFFLINE_ANCHORS:
        assert anchor in argv
    block = out["splash"]["offline_continue"]
    assert block["clicked"] is True and block["skipped"] is None
    assert block["hwnd"] == 41 and block["root_title"] == "EA Splash Screen"
    assert block["exe"].endswith("EALaunchHelper.exe") and block["pid"] == 404
    assert block["route"] == "screen" and block["anchors"] == ["Unable to connect"]
    assert block["matched"] == "tail" and block["anchor_px"] == 25
    assert block["box"] == [1200, 880, 160, 40]
    assert block["attempts"][0]["post_click"]["phrase_still_reads"] is False
