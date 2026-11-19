"""The EA splash dismissal in the pilot's launch path (JR 2026-11-19).

With EA Desktop in offline mode `EALaunchHelper.exe` opens its shared-RTP splash and never receives
the launch-complete event, so the splash sits over Madden for the whole session
(`docs/reference/MADDEN_FAILURES.md`). The rule is now: wait for `Madden27.exe` — by exe name, never
by window title — then kill the splash holders. It replaces the click and Alt+F4 workarounds, and it
needs no input into an elevated window, so it also sidesteps the UIPI wall.

Everything here is synthetic: no real process is read, killed or started. The driver's own
`kill`/`run` verbs refuse inside pytest anyway, so every read and every kill is injected.
"""
import datetime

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
def quiet(monkeypatch):
    """No board, no ntfy, no real process table: a test never touches JR's PC."""
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: True)
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)


def table(*alive):
    """A process read: every watched name answered, `alive` ones True."""
    names = set(alive)
    return {name: name in names for name in jobs.splash_watch_names()}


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
    mode is by design, so the app holds no session to protect. The service and EA's browser child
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


def test_an_absent_helper_is_a_no_op_that_still_succeeds():
    """A machine with nothing to kill (the healthy online path, or a direct-exe start) is a success:
    the pass ran, `EADesktop` was there and killed, and no error is recorded."""
    w, calls = watch([GAME, EADESKTOP], pids=())
    w.poll()
    assert calls == [HELPER, LAUNCHER, EADESKTOP]       # asked; the driver found no PID to end
    assert w.receipt["dismissed"] is True
    assert w.receipt["found"] == [EADESKTOP]
    assert [entry["pids"] for entry in w.receipt["killed"]] == [[], [], []]
    assert w.receipt["errors"] == []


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


def test_an_access_denied_os_error_is_named_too():
    w, _ = watch([GAME, HELPER], kills={HELPER: OSError("[WinError 5] Access is denied")})
    w.poll()
    assert w.receipt["errors"][0]["access_denied"] is True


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
    assert calls == [HELPER, LAUNCHER, EADESKTOP]
    assert splash.receipt["killed"]


def test_a_wait_whose_game_never_appears_kills_nothing(monkeypatch):
    """The launch stops with no window; the splash was never dismissed because the game never
    existed, and the receipt says exactly that."""
    monkeypatch.setenv("MU_EA_LOG_DIR", "/nonexistent-ea-logs")
    calls = []
    splash = jobs._SplashWatch(processes=lambda: table(HELPER, LAUNCHER),
                               kill=lambda name: calls.append(name) or [])
    with pytest.raises(jobs.Stuck, match="no 'Madden NFL 27' window"):
        jobs._wait_window(_Pilot([[SPLASH_WINDOW]]), 6, splash=splash)
    assert calls == []
    assert splash.receipt["found"] == [] and splash.receipt["game_seen_at"] is None


# ------------------------------------------------------------------- the pre-launch clear
def test_a_queued_launch_clears_every_ea_process_before_the_start(monkeypatch):
    """JR 2026-11-19, and M-2230's measured fix: a helper alive with no game is a launch queued
    behind a dead one — or behind an unanswered EA permissions dialog *inside* `EADesktop`. So the
    clear takes the two helpers **and the app** before MMC starts."""
    calls = []
    monkeypatch.setattr(jobs, "splash_processes", lambda names=None: table(HELPER, LAUNCHER,
                                                                         EADESKTOP))
    monkeypatch.setattr(jobs, "kill_splash_holder", lambda name: calls.append(name) or [31])
    block = jobs.clear_splash_before_start()
    assert calls == [HELPER, LAUNCHER, EADESKTOP]
    assert block["found"] == [HELPER, LAUNCHER, EADESKTOP]
    assert [entry["name"] for entry in block["killed"]] == [HELPER, LAUNCHER, EADESKTOP]
    assert block["readable"] is True and block["skipped"] is None
    assert datetime.datetime.fromisoformat(block["at"])


def test_a_healthy_app_is_left_for_mmc_when_nothing_is_queued(monkeypatch):
    """Nothing stale means nothing queued: the app is what receives MMC's launch and is not killed
    before it is needed. The receipt says why it did nothing."""
    monkeypatch.setattr(jobs, "splash_processes", lambda names=None: table(EADESKTOP))
    monkeypatch.setattr(jobs, "kill_splash_holder", lambda name: pytest.fail("nothing to clear"))
    block = jobs.clear_splash_before_start()
    assert block["found"] == [EADESKTOP] and block["killed"] == [] and block["errors"] == []
    assert "left to receive MMC's launch" in block["skipped"]


def test_the_pre_launch_clear_leaves_a_running_game_and_its_helper_alone(monkeypatch):
    calls = []
    monkeypatch.setattr(jobs, "splash_processes", lambda names=None: table(GAME, HELPER, EADESKTOP))
    monkeypatch.setattr(jobs, "kill_splash_holder", lambda name: calls.append(name) or [])
    block = jobs.clear_splash_before_start()
    assert calls == []
    assert "already running" in block["skipped"]
    assert block["killed"] == []


def test_keep_splash_suppresses_the_pre_launch_clear_too(monkeypatch):
    calls = []
    monkeypatch.setattr(jobs, "splash_processes", lambda names=None: table(HELPER, EADESKTOP))
    monkeypatch.setattr(jobs, "kill_splash_holder", lambda name: calls.append(name) or [])
    block = jobs.clear_splash_before_start(keep_splash=True)
    assert calls == []
    assert block["kept"] is True and block["found"] == [HELPER, EADESKTOP]


def test_a_refused_pre_launch_kill_is_recorded_and_the_start_carries_on(monkeypatch):
    def refuse(name):
        raise win.WinError("refusing to kill elevated (or unreadable) process EALaunchHelper.exe pid 9")

    monkeypatch.setattr(jobs, "splash_processes", lambda names=None: table(HELPER, LAUNCHER))
    monkeypatch.setattr(jobs, "kill_splash_holder", refuse)
    block = jobs.clear_splash_before_start()          # must not raise
    assert block["killed"] == []
    assert [(e["name"], e["access_denied"]) for e in block["errors"]] == [
        (HELPER, True), (LAUNCHER, True)]


def test_an_unreadable_machine_clears_nothing(monkeypatch):
    monkeypatch.setattr(jobs, "splash_processes", lambda names=None: None)
    monkeypatch.setattr(jobs, "kill_splash_holder", lambda name: pytest.fail("must not kill"))
    block = jobs.clear_splash_before_start()
    assert block["readable"] is False and block["killed"] == [] and block["found"] == []


# -------------------------------------------------------------------------- the jobs' receipts
def _launch(tmp_path, monkeypatch, keep_splash=False):
    """`jobs.launch` against the scripted fake, with the process read and the kill injected."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    monkeypatch.setattr(jobs, "splash_processes",
                        lambda names=None: table(GAME, HELPER, LAUNCHER, EADESKTOP))
    killed = []
    monkeypatch.setattr(jobs, "kill_splash_holder", lambda name: killed.append(name) or [77])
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
    assert killed == [HELPER, LAUNCHER, EADESKTOP]
    block = out["splash"]
    assert block["dismissed"] is True and block["kept"] is False
    assert block["found"] == [HELPER, LAUNCHER, EADESKTOP]
    assert block["killed"] == [{"name": name, "pids": [77]}
                               for name in (HELPER, LAUNCHER, EADESKTOP)]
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

    monkeypatch.setattr(jobs, "splash_processes", lambda names=None: table(GAME, HELPER))

    def refuse(name):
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


# ------------------------------------------------------------------------------------ the CLI
def test_the_launch_clears_before_the_start_and_dismisses_after_it(tmp_path, monkeypatch):
    """The two halves in one run: the stale helper is cleared before MMC starts (no game yet), then
    the dismissal kills the three once the game exists. Both are on `result.json`."""
    from tests.test_madden_pilot_jobs import fake_madden, make_pilot

    reads = [table(HELPER, LAUNCHER, EADESKTOP), table(GAME, HELPER, LAUNCHER, EADESKTOP)]
    monkeypatch.setattr(jobs, "splash_processes",
                        lambda names=None: reads.pop(0) if len(reads) > 1 else reads[0])
    killed = []
    monkeypatch.setattr(jobs, "kill_splash_holder", lambda name: killed.append(name) or [5])
    out = jobs.launch(make_pilot(tmp_path, fake_madden()[0]), pack="Mu Test",
                      run=lambda argv: None, madden_running=lambda: False,
                      manager_running=lambda: False, process_identity=lambda: None,
                      fingerprint=lambda pack: {"pack": pack}, preflight=False)
    assert out["status"] == "ok", out
    assert killed[:3] == [HELPER, LAUNCHER, EADESKTOP]   # the pre-launch clear, in order
    assert killed[-3:] == [HELPER, LAUNCHER, EADESKTOP]  # then the dismissal
    pre = out["splash"]["prelaunch"]
    assert pre["found"] == [HELPER, LAUNCHER, EADESKTOP] and pre["skipped"] is None
    assert [entry["name"] for entry in pre["killed"]] == [HELPER, LAUNCHER, EADESKTOP]
    assert out["splash"]["dismissed"] is True


def test_both_launching_subcommands_take_keep_splash_and_others_do_not():
    from tools.madden_pilot.__main__ import build_parser

    parser = build_parser()

    def takes(job):
        sub = next(a for a in parser._actions if getattr(a, "choices", None) and job in a.choices)
        return "--keep-splash" in sub.choices[job]._option_string_actions

    assert takes("launch") and takes("boot-game")
    assert not takes("sim-season") and not takes("advance") and not takes("watch-game")
