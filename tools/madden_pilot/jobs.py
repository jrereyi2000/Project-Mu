"""Pilot jobs (docs/done/MADDEN_PILOT_AND_TUNING_PLAN.md section 2.3).

Each job takes a navigate.Pilot (clone_save only uses its run_dir), writes run_dir/result.json,
sends one ntfy summary through pipeline.notify (on finish, refusal and stop) and returns the
result dict. `status` is one of:
  ok        the job did what it was asked
  refused   a safety rule said no before anything was pressed or written
  stopped   the pilot stopped (Stuck / Unknown / Forbidden; stop.json and the screenshot say where)
  pass / fail / unknown   verify_mods' check result

    launch(pilot, pack="Mu Base")
    clone_save(pilot, src="CAREER-MU2026", dst="CAREER-TUNE-<name>")
    sim_season(pilot, save="CAREER-TUNE-<name>", to="week N" | "regular-season-end" | "playoffs-end")
    sim_season(pilot, save="CAREER-MU<name>", to="week N", managed=True)
    advance(pilot, save="CAREER-TUNE-<name>")
    watch_game(pilot, save="CAREER-TUNE-<name>", to="kickoff" | "halftime" | "supersim")
    boot_game(pilot, save="CAREER-TUNE-<name>", to="pregame" | "kickoff")
    catch_up(pilot, save="CAREER-<name>", to_week=None, dsn=None)
    set_setting(pilot, path="A>B>C", value="V")
    verify_mods(pilot, check="first_down_line")
    select_draft_class(pilot, season=2030, save_dir=None)
    quit_franchise(pilot, allow_quit=False)

Safety (plan D1, S7, section 2.5): saves are only cloned to, and only simmed as, CAREER-TUNE-*;
the clone never overwrites a file that isn't CAREER-TUNE-*; sim_season refuses while
pipeline.watch_save runs (a clone keeps the original's LeagueID, so the watcher would ingest it
into the real franchise database); quitting a franchise that isn't TUNE-* is refused unless
allow_quit (quitting writes <save>-AUTOSAVE).

The managed-save allowance (CLOSE_OUT_CHECKLIST P7-00e, JR 2026-11-12) adds one explicit second
class and loosens nothing: sim_season also accepts a CAREER-MU* save, but only when the caller
passes managed=True (`--managed`), and CAREER-MUBASE is refused even then because it is the
hash-pinned baseline that must never be simulated (P7-00a). Without --managed a CAREER-MU* save
is refused exactly as before, and every other name is refused with or without it. clone_save,
advance and watch_game stay CAREER-TUNE-* only.

A CAREER-TUNE-* clone's sha256 is a guard (JR 2026-11-19, M-2113 decision 7; MADDEN_PILOT.md
§5.9): `_guard_clone_sha` reads it once before any job launches or presses a key, the `job` wrapper
puts it on the receipt (`save_sha256`, `save_sha`, `save_sha256_after`) and records what the run
left in `data/pilot_runs/.save_shas.json`, and a clone another writer changed is refused with both
hashes named unless `--allow-changed-save`. The managed CAREER-MU* class is not guarded, and the
clone's own `-AUTOSAVE` pair is not the guard (every advance rewrites it). Mu's own writers
re-record the clone they wrote (JR D36: `record_save_sha`, used by the league office and
`facescan_build save`), and a sanctioned writer only records a write it made **itself**: it passes
the clone's sha as it read it, and a registry record that disagrees is left alone, so a foreign
change that landed just before the write is still refused by the next job (`SaveShaForeignChange`,
audit-10 M-2214 N1). A crash records `status: crashed` instead of leaving the pre-run sha, a
registry that exists but cannot be read is refused rather than replaced (`SaveShasError`), one
writer at a time under a lock file, and the AUTOSAVE→clone copy is a temp file plus `os.replace`,
so an interrupted copy leaves the old clone rather than a truncated one (N2).

catch_up is the opposite of sim_season (NFL_WEEKLY_MIRROR_PLAN.md section 2.12): the real
CAREER-* franchise, with pipeline.watch_save running. It sims one week, saves, quits to the main
menu so the franchise is closed, waits for the league office to write that week's mirror, and
repeats until the first LIVE week (or --to-week). It refuses a CAREER-TUNE-* clone, a stopped
watcher, a disabled mirror and a next week that is not CATCH_UP.

watch_game is the one job allowed to start a season game (VISUAL_MOD_CHECK_PLAN.md section 2.5):
it presses PLAY SEASON GAME through the pilot's own policy (the catalog's HUB_GAMEDAY still
allows ADVANCE WEEK alone), walks the pregame to kickoff, writes `ready.json` immediately before
its hold, and holds still while a caller records. --to halftime walks JR's D2 supersim recipe to
the last play of the half; --to supersim holds on the positioned SUPERSIM_MENU. It never calls
a play except that half's last snap.

boot_game (CLOSE_OUT_CHECKLIST P8-12) boots straight into the user's own game and stops before
any football key (its last key is a menu one): launch -> the save's own tile -> the hub, whose
header must be the save's regular-season week -> GAMEDAY -> PLAY SEASON GAME -> the pregame
readiness screen, or the kickoff for --to kickoff. A timeout or an unrecognised screen is the
designed hand-back to JR (`handback.json`, status "handback") instead of a stop.
"""
import contextlib
import datetime
import functools
import hashlib
import importlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from tools.madden_pilot.navigate import (
    ROOT, TITLE, Forbidden, PilotStop, Stuck, Unknown, clear_loaded_franchise, same_option,
    read_loaded_franchise as navigate_read_loaded,
)
from tools.madden_pilot.screens import UNKNOWN, extract_clock, label_match, norm, unknown_signature
from tools.madden_pilot import header_band, sim, win
from tools import draft_class_store

DEFAULT_SAVES_DIR = "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/"
TUNE_SAVE_PREFIX = "CAREER-TUNE-"
MANAGED_SAVE_PREFIX = "CAREER-MU"      # the canonical franchise's managed saves (CAREER-MU2026)
PINNED_BASELINE_SAVE = "CAREER-MUBASE"  # hash-pinned; never simulated (P7-00a)
CAREER_PREFIX = "CAREER-"
BASELINE_SAVE = "CAREER-MU2026"
DEFAULT_PACK = "Mu Base"
MANAGER_EXE = "MMCModManager.exe"
CMD_EXE_FALLBACK = "/mnt/c/Windows/System32/cmd.exe"   # where cmd.exe is when PATH has it not (M-1331)
DEFAULT_MANAGER_DIR = "/mnt/c/Madden27Modding/MMC_Modding_Tools_v1.1.0.7/MMC_ModManager_v1.1.0.7"
WATCHER_PS = ["ps", "-eo", "args"]          # every process's command line; no shell, no grep
WATCHER_MODULE = "pipeline.watch_save"
_PYTHON_EXE = re.compile(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", re.I)

# Every screen a loaded franchise can open on. A live event takes the focus on load: at the Free
# agency frenzy Madden opens the LIVE EVENT tab, not GAMEDAY (2026-11-10).
HUBS = ("HUB_WEEKLY", "HUB_GAMEDAY", "HUB_OTHER", "HUB_OPTIONS", "HUB_ROSTER", "HUB_WEEKLY_DRAFT_CARD",
        "HUB_BYE",
        "LIVE_EVENT_FRENZY", "LIVE_EVENT_PAGE_ENDED",
        "LIVE_EVENT_FRENZY_MODAL", "FREE_AGENCY_ENDED", "DRAFT_HUB", "DRAFT_LAUNCH")
# What a launch may land on. The main menu's Franchise panel reads as FRANCHISE_LANDING, and a
# one-mode menu (Mu Franchise Only) has no other panel, so it reads as FRANCHISE_LANDING too
# (live 2026-11-11 on Mu Test: Back on it opens EXIT MADDEN). FRANCHISE_LIST is a warm start.
# MAIN_MENU_RAIL is the vanilla pack's main menu (the horizontal rail with ULTIMATE TEAM
# highlighted): two healthy launches on 2026-11-19 reported `stopped` because it was missing here
# although `MAIN_MENU_SCREENS`, `navigate._CLEAR_LOADED_SCREENS` and `step_advance.MENU_LANDINGS`
# all include it (M-2246, M-2247).
MENU_SCREENS = ("MAIN_MENU", "MAIN_MENU_RAIL", "FRANCHISE_LANDING", "FRANCHISE_LIST", *HUBS)
# The launch's landing screen as a second signal that the pack loaded into the UI (audit-cp M-3037).
# A one-mode menu mod (Mu Franchise Only) has no ULTIMATE TEAM rail, so a run whose pack enables it
# opens FRANCHISE_LANDING; landing on the vanilla rail instead means the mod did not reach the UI
# even when MMC applied it (M-3036: all four retracted runs landed on MAIN_MENU_RAIL).
LANDING_MODDED_SCREENS = ("FRANCHISE_LANDING", "FRANCHISE_LIST", *HUBS)
LANDING_VANILLA_SCREENS = ("MAIN_MENU", "MAIN_MENU_RAIL")
# The mod whose presence makes the landing screen probative: `Mu_FranchiseOnly_b3487916.fbmod`.
FRANCHISE_ONLY_MOD = "mu_franchiseonly"
# The catalogued screens a cold boot shows before the menu, in order: the MMC warning, the
# EA/MADDEN splash and the title. One Space takes each (the warning's OK is its default).
BOOT_SCREENS = ("BOOT_SPLASH", "TITLE_SCREEN")
# After the EA TRAX music menu closes, the frame before the MMC warning carries no readable UI;
# the measured route presses Space on it, at most this many times (halftime-capture-2, 2026-11-13).
BOOT_BLIND_PRESSES = 2
TITLE_QUIT_TIMEOUT = 120                  # seconds to press the title's own control to a menu (LV2)
# A saved frame taken with a franchise loaded still reads as the title for seconds after a quit-game
# (`EASPORTS / O MADDEN$27`, audit-11 LV2 finding 1), so `quit` holds the boot screen over this many
# looks before it presses the title's prompt or walks its route.
BOOT_HOLD_LOOKS = 3
BOOT_HOLD_POLL = 2.0
MAX_SIM_WEEKS = 30                 # safety cap on NEXT WEEK presses in one run (a preseason start
                                   # reaches the regular season first, M-4391 F1; an offseason start
                                   # is refused outright, M-4403 F4)
ADVANCE_STOP_TIMEOUT = 90          # seconds an `advance` waits for a catalogued landing screen
SIM_TIMEOUT = 240                  # seconds for one NEXT WEEK (spike: under 20 s)
LOAD_TIMEOUT = 120                 # seconds for a franchise to load (spike: about 25 s)
LAUNCH_TIMEOUT = 300               # seconds for Madden's window and first menu
LAUNCH_MIN_TIMEOUT = 10            # a launch budget under this cannot reach a menu (audit-h5 F2)
# The Mod Manager applies the pack itself and then hands the launch to EA Desktop (M-1783). Once
# MMCModManager.exe has exited, the game either appears within a few seconds or EA dropped it —
# waiting out the rest of `--launch-timeout` (600 s on a pack switch) tells nobody anything, so a
# manager that has been seen running and is now gone gets this grace for the window, then the run
# hands back naming the EA client instead. `--launch-grace` overrides it, validated like the
# launch budgets below.
MANAGER_EXIT_GRACE = 60            # seconds to keep waiting once MMCModManager.exe has exited
MANAGER_GRACE_MIN = 10             # a grace under this cannot cover EA's own window hand-off
# A live manager that writes nothing is stuck, not working (Tier T, M-1838, 2026-11-17). MMC ran
# its elevated symlink step, the elevation was never approved ("The operation was canceled by the
# user"), and the manager then sat on a modal `Frosty Mod Manager` dialog with an empty
# `ModData\Mu Test`. Because WSL interop waits on the whole process tree, the pilot spent 20 minutes
# inside `cmd.exe /c start`: `_wait_window` never ran, so `--launch-timeout 900` could not expire and
# `--launch-grace` never applied (it only fires once the manager has **exited**). While the manager
# is alive the window wait now samples what it writes; nothing advancing for this long is a
# hand-back naming the elevation, not a wait to the end of the launch budget.
LAUNCH_STALL = 240                 # seconds a live manager may make no progress before the wait stops
LAUNCH_STALL_MIN = 30              # a stall under this could cut a genuine pack copy short
# The programs a launch depends on besides the game itself: when one of them holds a titled
# window, the launch is waiting on **that** window and a person has to answer it (measured
# 2026-11-24, MADDEN_FAILURES.md §6 item 3: MMC's own `Update Profile SDK` dialog after a game
# patch blocked the apply for 4.21 min while the stall message named the elevated symlink step).
# A stall report lists their visible window titles; nothing is ever pressed on them — the pilot
# still acts on Madden27.exe's own window alone.
LAUNCH_DEPENDENCY_PROCESSES = ("MMCModManager.exe", "EADesktop.exe",
                               "EAAntiCheat.GameServiceLauncher.exe")
# What those programs are called in a message a person reads ("MMC has a dialog open").
DEPENDENCY_LABELS = {"mmcmodmanager.exe": "MMC Mod Manager",
                     "eadesktop.exe": "EA Desktop",
                     "eaanticheat.gameservicelauncher.exe": "EA's anti-cheat launcher"}
# A cold boot that gets its window and then never leaves the load is the other long blind wait
# (M-1865 Scope C; M-1863 §4; MADDEN_PILOT.md §5.7). Run 014233 showed the MADDEN/EA load art for
# 21 looks (73 s) with nothing changing, and the menu wait still had the rest of its 600 s budget
# to burn: a load that will never finish cost the launch budget instead of a hand-back. The menu
# wait now samples the frame it is looking at — the discovery-side twin of `--launch-stall`'s
# file/mtime/window-title sample — and stops once that has not changed for `--load-stall` seconds.
LOAD_STALL = 120                   # seconds a stationary pre-menu frame may sit before the hand-back
LOAD_STALL_MIN = 60                # the measured healthy load is ~25 s; a shorter cap is a guess
# How long `_start_madden` waits for the launch callable itself before it hands the launch to the
# window wait (audit A1 HIGH-1). A runner that has not returned by then is a launch still in
# progress — `cmd.exe /c start` on a blocked MMC is exactly that — and the caps above judge it.
LAUNCH_SETTLE = 0.25               # seconds to wait for an immediate launch failure to surface
MODDATA_DIR_ENV = "MU_MODDATA_DIR"  # overrides the ModData root (the manager's per-pack folder)
MODDATA_SUBPATH = ("Program Files", "EA Games", "Madden NFL 27", "ModData")   # under /mnt/c
CRASHLOG_LINES = 6                 # MMC crashlog lines quoted in an applied-tree refusal (M-2584)
# `launch_started` is WSL's `time_ns`, while `mods.json` and the `.fbmod`s carry NTFS mtimes: the two
# clocks can disagree by a tick, so the freshness test allows this much (audit-c1 F5 on M-2588).
CLOCK_TOLERANCE_NS = 2 * 10**9     # 2 s
STALL_SCAN_MAX = 5000              # file entries recorded per sample; a pack switch writes thousands
MANAGER_OWN_FILES = ("run.bat",)   # MMC's own per-launch script, written before it applies the pack
# EA Desktop's own launch logs are the only place a dropped launch says why (M-1783): the client
# can be signed in, windowless and `criticalOffline`, and nothing on the box reports that.
EA_LOG_DIR_ENV = "MU_EA_LOG_DIR"   # overrides the directory the diagnosis reads
EA_LOG_FILES = ("EALaunchHelper.log", "EALauncher.log", "EADesktop.log")
EA_LOG_SUBDIR = ("AppData", "Local", "Electronic Arts", "EA Desktop", "Logs")
EA_LOG_TAIL_LINES = 400            # how much of the newest log is scanned
EA_LOG_MATCH_LINES = 6             # how many matching lines the hand-back keeps
EA_LOG_LINE_MAX = 400              # a log line's own cap in result.json
EA_LOG_TOKENS = ("criticaloffline", "gamelaunch", "rtp", "permissions", "buttonindex")
# `permissions`/`buttonindex` are the queued-launch class of 2026-11-19 (`MADDEN_FAILURES.md` §7): the
# splash held a launch behind EA's `This game requires permissions` dialog, the dialog's answer (or its
# absence) is a `buttonIndex` line, and without these two tokens the diagnosis quoted nothing that
# named either — the launch looked silent.
# EA Desktop's OFFLINE MODE is a different state from `criticalOffline`. It used to be refused as
# the state that ruins a run (JR's measurement, 2026-11-18, M-1917: the shared RTP splash sat over
# Madden for the whole session and turning offline mode off dismissed it). **That is history, not the
# rule** (D38, JR 2026-11-19): offline mode is supported, the splash is dismissed once
# `Madden27.exe` exists, and the measured cause of the 2026-11-19 queue was an unanswered
# permissions dialog (M-2230). The probe below still reads the state, and the preflight reports it.
# The state is EA's own: its client logs every event with an `"offline": true|false` field
# (`EADesktop.log` / `EADesktopVerbose.log`; measured on JR's box 2026-11-18: 90 `true` readings
# through the offline session, then `false` on every heartbeat after the fix), and the last reading
# wins. That is the signal this probe reads. **The helper's shared-RTP-splash lines are NOT one**:
# `rtp_shared_splash` is a statsig gate that is true and `Splash window started` is logged on every
# launch, including the online ones measured the same morning (`"offline":false` on the same event),
# so using them would refuse healthy runs. Read-only, bounded, and no evidence at all is a pass.
EA_OFFLINE_LOG_GLOBS = ("EADesktop*.log", "IGO_EADesktop_*.log")
EA_OFFLINE_CONFIG_GLOBS = ("*.json", "*.cfg", "*.ini", "settings/*.json")
EA_OFFLINE_FILES_MAX = 40          # bounded scan: how many candidate files are opened at most
EA_OFFLINE_FRESH_S = 1800          # a log not written for this long says nothing about now
# The keys each source documents, and the values they carry. The client's telemetry writes
# `"offline": true|false`; a config build writes `offlineMode`/`isOffline`. A bare `offline` in a
# config file, or `offlineMode` in a telemetry event, is not this state (audit-codex P3, M-1995):
# the two sources are matched against their own keys only. `criticalOffline` is a different field
# and is read by `ea_critical_offline`; matching the quoted key keeps the two apart.
EA_OFFLINE_LOG_KEYS = ("offline",)
EA_OFFLINE_CONFIG_KEYS = ("offlinemode", "isoffline")
_EA_OFFLINE_KEY_RE = re.compile(
    r'"(?P<key>offline|offlinemode|isoffline)"\s*:\s*"?'
    r'(?P<value>enabled|disabled|true|false|yes|no|on|off|1|0)\b', re.IGNORECASE)
_EA_OFFLINE_PLAIN_RE = re.compile(
    r'(?<![a-z])(?P<key>offline|offlinemode|isoffline)\s*[:=]\s*"?'
    r'(?P<value>enabled|disabled|true|false|yes|no|on|off|1|0)\b', re.IGNORECASE)
EA_OFFLINE_WORDS = (("enabled", True), ("disabled", False), ("true", True), ("false", False),
                    ("yes", True), ("no", False), ("on", True), ("off", False), ("1", True),
                    ("0", False))
# The direct route's opt-in (`--direct-exe`, M-1987): MMC applies the pack once, then the game's own
# exe is started with no `EALauncher`/RTP hand-off, which is the possible route round the offline-mode
# splash. The receipt always names the route (`mmc` or `direct-exe`), so a direct start is never read
# as an MMC launch.
DIRECT_EXE_NAME = "Madden27.exe"    # the exe the direct route starts (GAME_PROCESS below)
# The EA **session** is the state neither `ea-client` nor `ea-offline-mode` can see (tier-t-retry's
# measurement, 2026-11-18, M-2011): the client passes both — `offline: false` and a main window
# present — and still cannot launch, because its refresh token is dead and it sits on "Sign in to
# your EA Account". EA's own log names it: the client's FSM sits on
# `DesktopFSM[...]: state changed: X -> awaitingAuthentication` and its token refresh then fails
# with `"refresh_token is invalid","code":100105`, repeating every 30 minutes. This probe reads the
# FSM state and refuses in seconds with the one fix that clears it, which no pilot action can:
# sign in to EA Desktop again.
#
# **`has-auth:` is not the signal (audit-c1 F1 on `4739eadd`, M-2051/M-2064, 2026-11-18).** Every
# external launch writes `has-auth:[false]` whether the client is signed in or not — JR's real logs
# carry 31 of them and `has-auth:[true]` **zero** times — and a signed-in client's `Successful
# launch` follows 30 ms later. So the old row refused healthy second launches of an evening
# (tier-t-retry launch7, tier-t-capture-2) and a "later `has-auth:[true]` wins" escape could never
# fire. Only the FSM state plus its later dead-token line decides.
EA_SESSION_LOG_GLOBS = ("EADesktop*.log",)
EA_SESSION_FRESH_S = 1800          # the dead-token client retries every 30 min; a stale log says nothing
# The state the client sits on when it cannot answer a launch, and the two states that are fine (a
# signed-in client above all: `tempOffline` launched fine at 00:08 and 00:20Z on 2026-11-18).
EA_SESSION_BLOCKED_STATE = "awaitingauthentication"
EA_SESSION_OK_STATES = ("authenticated", "tempoffline")
# The token failure that has to follow the blocked state in the same log. `"code":100105` is the
# exact marker both auditors named (M-2051, audit-codex-2); whitespace is stripped from the marker
# and the line alike before matching, so `"code": 100105` matches too (audit-c1 F2's lesson: the
# old `refresh_token is invalid` marker kept its spaces and could never match a flattened line).
# The bare phrase `refresh_token is invalid` is not a refusal on its own: EA's telemetry writes it
# in several contexts, and only the token-refresh failure carries the code.
EA_SESSION_DEAD_TOKEN_MARKERS = tuple(
    re.sub(r"\s+", "", marker).lower() for marker in ('"code":100105',))
EA_SESSION_FSM_RE = re.compile(
    r"DesktopFSM\[[^\]]*\]:\s*state changed:\s*\S+\s*->\s*(?P<to>[A-Za-z()]+)")
# A leftover launch helper is the other half of the same failure (M-2011): MMC hands the launch to
# EA, `EALaunchHelper.exe` waits its own 60 s watchdog for a launch-complete event that never comes,
# and the helper still running afterwards belongs to a launch that never finished. Nothing looked
# for it (`mod-manager` looks for MMC only), so failed launches piled up unseen.
EA_HELPER = "EALaunchHelper.exe"
EA_HELPER_WATCHDOG_S = 60          # the helper's own watchdog interval, from its log
EA_HELPER_WHY = ("a leftover EALaunchHelper.exe is still running while Madden is not: the previous "
                 f"launch never completed (the helper waits its own {EA_HELPER_WATCHDOG_S} s "
                 "watchdog for a launch-complete event that never came)")
# **The splash dismissal** (JR 2026-11-19): wait for the game's own process, then kill the processes
# that hold the splash. It replaces the click and Alt+F4 workarounds we tried on 2026-11-19, and it
# needs no input into the game's window, which is what makes it the only workable route here.
# `MADDEN_FAILURES.md`'s shared-RTP-splash entry is why: `EALaunchHelper.exe` opens its `EA Splash
# Screen` on **every** launch and it is only dismissed by a kill. Two measured shapes of it:
# with EA Desktop in offline mode the helper never receives the launch-complete event and the splash
# sits over the game for the whole session (2026-11-18, M-1917); on 2026-11-19 the splash held a
# launch queued behind an unanswered `This game requires permissions` dialog, and the client's own
# logs were `authenticated`/`offline:false` — so offline mode is not the measured cause of that one
# (M-2230 (1)), and the splash is not a symptom to wait out either way.
# JR's ruling (2026-11-19, in session): **`EADesktop.exe` is killed too** — the game holds its
# entitlement with the app gone, so there is no sign-in session to protect, and the app is otherwise
# just a shell that survives every launch. So all three go once `Madden27.exe` exists.
# **And a queued or stuck launch is cleared before the start**: a helper left by an earlier launch
# waits its own watchdog and holds the splash, so the next hand-off lands behind it and no game
# appears; on 2026-11-19 the queue came from an unanswered `This game requires permissions` dialog
# inside `EADesktop` itself, and killing **every** EA process was the fix that worked (M-2230). So
# when a helper is alive with no game, the clear kills the helpers *and* the app. With no stale
# helper there is nothing queued, and `EADesktop.exe` is left alone — it is what receives MMC's launch.
SPLASH_CLEAR_BEFORE = ("EALaunchHelper.exe", "EALauncher.exe")   # a stale one means a queued launch
SPLASH_HOLDERS = (*SPLASH_CLEAR_BEFORE, "EADesktop.exe")         # killed once the game exists
# What is deliberately left alive, and why, on every launch receipt. `EABackgroundService.exe` is a
# service (it serves the app, and it is not the splash), and `EACefSubProcess.exe` is the client's
# browser/overlay child — killing either is a wider blast radius than the splash is worth, and
# neither has been measured respawning the splash (JR, 2026-11-19, board M-2224).
SPLASH_LEFT = {
    "EABackgroundService.exe": "an EA service, not the splash",
    "EACefSubProcess.exe": "EA's browser/overlay child; left alone until one is measured respawning "
                           "the splash",
}
# A kill the OS or the driver refused (an elevated helper, `taskkill` denied) is recorded as such and
# the launch carries on: the game is already up, so a splash problem must never fail a launch.
SPLASH_DENIED_MARKERS = ("access is denied", "access denied", "accessdenied", "elevated",
                         "permission denied", "not permitted")
# ------------------------------------------------------------------------ preflight (M-1843)
# Before anything launches, the states that doom a live run are named and refused in seconds
# instead of being discovered after ten minutes (M-1783's blind EA wait, M-1838's 20-minute
# manager hang, M-1843's queued preflight). Everything here is read-only: no key, no write, no
# start. Each check answers with what it saw, so `result.json` records a healthy start as well as
# a refusal.
EA_PROCESS = "EADesktop.exe"        # what MMC hands the launch to; no client, no window
GAME_PROCESS = "Madden27.exe"       # the game itself (a drive job needs it running)
SPLASH_GAME = GAME_PROCESS          # the splash wait ends the moment this process exists (JR 2026-11-19)
# The offline splash's own button (JR 2026-11-29). On a firewalled box EA cannot connect, the shared
# RTP splash offers `Continue with local data`, and nothing starts until it is pressed: `find_window`
# refuses that window because its owner is not `Madden27.exe`, so the press is a mouse click at the
# words OCR reads (`win_agent click --title … --phrase …`), not a key (`PC2_RUNBOOK.md` §3).
OFFLINE_SPLASH_TITLE = "EA Splash Screen"
OFFLINE_CONTINUE_PHRASE = "Continue with local data"
# 6 attempts 20 s apart (restored to `98a905d6`'s bound, audit-cp MED-1 on `64c08699`): PC-2 measured
# the dialog taking about 40 s to draw, and an attempt is spent whenever the splash window exists —
# including a `click --screen` refusal because the phrase has not drawn yet — so 3 × 12 s gave up
# before the button could appear. Still bounded: a splash that will not move is reported, not clicked
# forever, and the launch's own budget remains the outer bound.
OFFLINE_CLICK_ATTEMPTS = 6
OFFLINE_CLICK_GAP_S = 20.0          # seconds between presses, so one click can land before the next
# **Off by default** (audit-cp M-2953 H2): the press is an input into a window the guarded key path
# refuses, and on PC-1 (many agent terminals, and an online box whose dialog never appears) it could
# only ever be a misclick. A box opts in explicitly with `MU_PILOT_OFFLINE_CONTINUE=1` **and** must
# report `MU_BOX=pc2`; every other box records `skipped: "not enabled"` and sends no click argv.
OFFLINE_CONTINUE_ENV = "MU_PILOT_OFFLINE_CONTINUE"
OFFLINE_CONTINUE_BOX = "pc2"
# What proves the frame is EA's dialog and not another window's text: the client says why it cannot
# connect. At least one must read on the screen before any press (`win_agent click --screen`).
OFFLINE_ANCHORS = ("Unable to connect", "EC:10610")
TASKLIST_FALLBACK = "/mnt/c/Windows/System32/tasklist.exe"   # cmd.exe's own folder (M-1331)
PREFLIGHT_LOG_LINES = 400           # how much of EA's newest log decides `criticalOffline`
MANAGER_OPEN_WHY = ("MMCModManager.exe is already open: close it and launch again — a second "
                    "`start` only focuses the open window (and two managers race over ModData), so "
                    "the pack is never applied")
CATCH_UP_WRITE_TIMEOUT = 15 * 60   # seconds to wait for the league office's WRITTEN mirror week
CATCH_UP_POLL = 5.0                # seconds between nfl_mirror_weeks reads while waiting
MAX_CATCH_UP_WEEKS = 30            # safety cap on one catch-up run (NFL_WEEKLY_MIRROR_PLAN §2.12)
CATCH_UP_SEASON = 2026             # fallback mirror season when the settings row has none
PRO_BOWL_WEEK = 22                 # Madden's no-game stop between the conference and the Super Bowl
PRO_BOWL = "PRO_BOWL"              # a progression stop with no real NFL week and no mirror row

# watch_game (VISUAL_MOD_CHECK_PLAN.md 2.5; the spike S-1 numbers are in the plan's 2.5a).
MIDPLAY_PAUSE_RETRIES = 3          # pause menus re-opened after a mid-play pause (JR)
DEAD_BALL_TIMEOUT = 30             # seconds to wait for the clock to settle
SIM_STOP_BEFORE_S = 30             # JR: play-by-play from here, never a coarse sim
HALFTIME_DRIVE_SIMS = 2           # the measured D2 recipe: two drives, guarded
RECORD_MAX_S = 600                 # one capture may cover a whole halftime show
WATCH_TARGETS = ("kickoff", "halftime", "supersim")   # what watch-game drives to

# The game itself, or a frame of it (M-1284 H1): the animating sim view and a penalty banner read
# as UNKNOWN before 6db47ce4 grew catalog entries, and every in-game route branched on UNKNOWN, so
# frames that had always taken the measured Escape started stopping the run instead. Every route
# below names them together with UNKNOWN now.
IN_PLAY_SCREENS = (UNKNOWN, "GAME_KICKOFF", "GAME_KICKOFF_RECEIVE", "GAME_PLAY_CALL",
                   "SIM_LIVE", "PENALTY")
LOADING_SCREENS = (UNKNOWN, "SIM_LIVE", "PENALTY")   # a frame of the game, not a menu
# A CHANGE OF POSSESSION sims a whole drive. JR's number for the safe margin is still open (M-1284
# Q3), so this takes the conservative side: a drive is only pressed when the quarter has more than
# the longest measured recipe (Q2 11:00 after NEXT QUARTER) left on it. Below it, one play per press.
SIM_DRIVE_BUDGET_S = 600
# The play call right after a kickoff; SUPER SIM is not in the pause menu until a snap has run.
FIRST_PLAY_CLOCK_S = 600
# The ready marker's cue anchor per target, the name the mod-check driver waits for.
WATCH_ANCHORS = {"kickoff": "kickoff", "halftime": "halftime_start", "supersim": "supersim_menu"}
READY_FILE = "ready.json"                 # written immediately before watch-game's hold
WATCH_MAX_HOLD = 600                      # --hold-seconds' upper bound (the plan's 1..600)
KICK_HOLD = 1.5                           # the kickoff is a Space hold, not a tap (JR, S-1)
PREGAME_TIMEOUT = 90                      # seconds for one pregame press to land
# The pregame presentation card as its two catalogued readings: GAME_PREGAME_PIVOT when OCR read
# its BACK footer, GAME_PREGAME_PRIMETIME when it did not (M-1801, 2026-11-16). Same card, same one
# unlabelled SELECT, so `_open_game` presses it for either.
PREGAME_SELECT_SCREENS = ("GAME_PREGAME_PIVOT", "GAME_PREGAME_PRIMETIME")
GAME_INTRO_TIMEOUT = 150                  # the unattended broadcast intro in watch-game
# Post-READY opening-graphics / intro allowance for `boot-game --to kickoff` (D29 Q3): live on
# 2026-11-14 measured ~87 s READY -> kickoff, and `--timeout` caps only the pre-READY stretch
# (GAMEDAY -> GAME_PREGAME_READY + READY confirm); the intro after READY gets this fixed 120 s.
BOOT_INTRO_TIMEOUT = 120
KICKOFF_MIN_TIMEOUT = 120                 # historical constant; --to kickoff uses the 10 s pre-READY floor
PAUSE_TIMEOUT = 30                        # seconds for Escape to open the pause menu
SUPERSIM_TIMEOUT = 30                     # seconds for the pause menu to open the supersim screen
SUPERSIM_SIM_TIMEOUT = 180                # one CHANGE OF POSSESSION runs about 2 min of clock
SUPERSIM_PLAY_TIMEOUT = 60                # one JUMP TO NEXT PLAY moves about 4 s of clock
HALFTIME_WINDOW = 20                      # under 20 s left in Q2 is the half's last play (D2)
HALFTIME_MIN_CLOCK = 1                    # 0:00 means the half is already over: do not resume
HALFTIME_MAX_PLAY_PRESSES = 320           # a quarter at ~4 s a JUMP TO NEXT PLAY is ~225 presses
HALFTIME_BLIND_READS = 10                 # unreadable clocks in a row before the job stops
LEAVE_TIMEOUT = 60                        # seconds for QUIT GAME to land on its confirmation
# How many more hub frames the week check reads before it hands back (P8-12 LV1): Windows OCR
# drops the lone week digit on most looks, and each tab step is another look at the same header.
WEEK_LOOKS = 6
# A hub caught mid fade-in after a load (FATWINDOW6 2028 WEEK 16, header max grey 123 < INK 150)
# is UNSETTLED: re-look, bounded, pressing no key, until the frame brightens or the bound runs out
# (M-5014 / audit-c1 M-5018). A bright unreadable header still refuses immediately (R1-b).
HUB_SETTLE_LOOKS = 4              # bounded re-looks for a dim/unsettled hub header
HUB_SETTLE_POLL = 0.75            # seconds between looks, through _idle (pilot.sleep/idle)
# Labels that reject, back out of or destroy something: watch-game never confirms one, whatever
# a quit-game dialog turns out to look like (JR, 2026-11-12).
CANCEL_WORDS = ("CANCEL", "NO", "BACK", "DELETE", "TRADE")

# Header words that mean the season moved past the playoffs (todo: not seen yet; guesses).
OFFSEASON_WORDS = ("OFFSEASON", "STAFF", "RE-SIGN", "RESIGN", "FREE AGENCY", "COMBINE", "PRO DAY",
                   "DRAFT", "UDFA", "CUTDOWN", "PRESEASON")

# Standalone phase lines, highest priority first: an offseason stop must win over a card that
# happens to say "SUPER BOWL THRILLER" (P2-02, 2026-11-10).
PHASE_WORDS = ("STAFF WEEK", "STAFF", "RE-SIGN", "RESIGN", "FREE AGENCY", "COMBINE", "PRO DAY", "DRAFT",
               "UDFA", "CUTDOWN", "PRESEASON", "OFFSEASON", "PRO BOWL", "SUPER BOWL",
               "CONFERENCE CHAMPIONSHIP", "CHAMPIONSHIP SUNDAY", "DIVISIONAL", "WILDCARD")

# Madden's eight offseason stops by the save's week_index (JR's walkthrough, MADDEN_OFFSEASON_WALKTHROUGH.md);
# the stage numbers in between are internal and never shown as a stop.
OFFSEASON_STOPS = {0: "STAFF", 1: "RE-SIGN", 2: "FA_PREP", 3: "FREE_AGENCY", 5: "COMBINE", 7: "PRO_DAY",
                   11: "DRAFT", 15: "RECAP_UDFA"}
STOP_ORDER = tuple(sorted(OFFSEASON_STOPS))

# "2026. WEEK 1" (OCR reads 1 as I or l, and may drop the space: "WEEKI")
_WEEK_RE = re.compile(r"\b(20\d\d)\s*[.:,]?\s*WEEK\s*([0-9IL|!O]{1,2})\b")
# A week token followed by a glyph that is not a digit: the cpu backend's measured "WEEK 1]" for
# "WEEK 11" (M-4299), where the second digit was drawn as a bracket. The token is a truncated read,
# not week 1, so the line is left to the header band's own pixels instead of believed. The bracket
# set also carries the shapes audit-cp's corpus sweep found on real frames — `1'`, `1"`, `1*`,
# `1>`, `1<`, `1[`, `1 |` and `1 ]` (M-4316 NIT: a cut digit is any non-alphanumeric mark after the
# token, with any spacing before it) — while a trailing `.` / `,` / `:` / `-` is punctuation or a
# label separator, not a cut digit, and stays a clean read (`WEEK 1:`, `WEEK 1 PRESEASON`).
_WEEK_TRUNCATED = re.compile(r"\b20\d\d\s*[.:,]?\s*WEEK\s*[0-9IL|!O]{1,2}\s*[\]\)\}/\\|!`'\"*><\[]+")
# A whole line that is only a week with no year ("WEEK 18", the GAMEDAY tab's own card): enough to
# know this frame is a regular-season hub, so a bare round word on it is a card, not the header
# (audit-cp M-3157 R2). Anchored to the whole line on purpose (M-3166 N-1): a news ticker sentence
# that merely mentions "Week 18 Top Performer" is not a week line, and the real WILDCARD-week hub
# carries exactly that ticker beside its "WILDCARD" header.
_WEEK_N_RE = re.compile(r"^\s*WEEK\s*[0-9IL|!O]{1,2}\s*$")
# OCR's measured three-letter form of the drawn `WEEK` (the second E lost): the 2026-12-14 fatigue
# frame `0190_HUB_WEEKLY` reads `2026: WEK 12` for a drawn `2026: WEEK 12`. Only the header line's
# own word right after the year counts (M-4878); the week still comes from the drawn pixels.
_WEEK_SHORT = re.compile(r"WEK")
_PHASE_RE = re.compile(r"\b(20\d\d)\s*[.:,]\s*([A-Z][A-Z &\-]{2,30})")
# A year and a WEEK-like token as the line's own last token, or with one short token in the digit
# cell after it: the header shape whose week digit OCR dropped or replaced (audit-c1 M-4342 N2).
_WEEK_LIKE = re.compile(r"\b(20\d\d)\s*[.:,]?\s*(WEEK\S*)((?:\s+\S+)*)\s*$")
# ------------------------------------------------------------------------------- helpers
def env(key, default=None):
    """A setting from the environment, else the project-root .env (pipeline.notify.env)."""
    v = os.environ.get(key)
    if v:
        return v
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from pipeline.notify import env as _env
        return _env(key, default)
    except Exception:
        return default


def saves_dir():
    return Path(env("MADDEN_SAVES_DIR", DEFAULT_SAVES_DIR))


def _runs_watch_save(line):
    """True when one `ps` command line is a python interpreter running pipeline.watch_save.

    The words alone are not the watcher: an `opencode run` prompt, an editor or a `grep` that
    merely mentions the module once made every pilot job refuse with "pipeline.watch_save is
    running" while none was (check-d, M-0855). The module has to be the interpreter's own
    argument, as `python3 -m pipeline.watch_save` or `python3 pipeline/watch_save.py`."""
    parts = [p.strip("'\"") for p in line.split()]
    if not parts:
        return False
    exe = parts[0].replace("\\", "/").rsplit("/", 1)[-1]
    if not _PYTHON_EXE.fullmatch(exe):
        return False
    args = parts[1:]
    for i, arg in enumerate(args):
        path = arg.replace("\\", "/")
        if path == "-m" and args[i + 1:i + 2] == [WATCHER_MODULE]:
            return True
        if path == "-m" + WATCHER_MODULE:
            return True
        head, _, name = path.rpartition("/")
        if name == "watch_save.py" and "pipeline" in head.split("/"):
            return True
    return False


def watcher_running():
    """True when a python interpreter actually runs pipeline.watch_save in WSL.

    A substring match is not enough (check-d, M-0855: this session's own `opencode run` prompt
    carries the module name, and every pilot job then refused while no watcher existed), so
    each process's own command line is read and only a python interpreter with the module as
    its argument counts. Reading `ps` directly also keeps the check from matching itself."""
    out = subprocess.run(WATCHER_PS, capture_output=True, text=True)
    return any(_runs_watch_save(line) for line in (out.stdout or "").splitlines())


def tile_name(save):
    """CAREER-TUNE-SPIKE -> TUNE-SPIKE (the franchise list drops the CAREER- prefix).

    A missing name gives '' rather than an AttributeError: a resumed call does not always carry
    `--save` (it lives in the session), and the tile is then read from the session instead
    (M-1349 MED-2)."""
    text = str(save or "")
    return text[len(CAREER_PREFIX):] if text.upper().startswith(CAREER_PREFIX) else text


def franchise_refusal(save, franchise, *, verb="driven"):
    """Shared T-22 tile rule for every in-place `--franchise` job (M-5756, M-5898 MED-1).

    A `--franchise` may name only a tile of the save's own class (`CAREER-MU*` -> `MU-*`,
    everything else -> `TUNE-*`) AND that save's own tile. A crossed pair (save X, franchise Y)
    is refused before any key, sim or copy; `boot_game`, `sim_season`, `watch_game`, `advance`
    and the stepped engine all use this one helper.
    """
    if not franchise:
        return None
    tile = norm(tile_name(franchise))
    save_tile = norm(tile_name(save))
    wanted = "MU" if str(save or "").upper().startswith(MANAGED_SAVE_PREFIX) else "TUNE"
    if not tile.startswith(wanted):
        return f"only a {wanted}-* franchise may be {verb} in place, not {franchise!r}"
    if tile != save_tile:
        if wanted == "MU":
            return (f"a managed run may be {verb} in place only on the save's own MU-* tile "
                    f"({tile_name(save)}), not {franchise!r}")
        return (f"save {save} is the {tile_name(save)} tile, not the --franchise "
                f"{tile_name(franchise)} (the save's own tile): refusing a crossed save and "
                f"franchise before pressing anything")
    return None


def _valid_save_name(name):
    return bool(name) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_\-]*", name) is not None


def _weekless_header_year(frame):
    """The year of the header line when it is a regular-season WEEK header with no week digit.

    Covers the shapes audit-c1 measured on ~274 real frames (M-4342 N2): a bare ``2026: WEEK``
    with nothing after it (216), ``WEEK/`` (26), ``WEEK]`` (21), ``WEEKU`` (8) and ``WEEKS`` (3).
    Only the header's own line qualifies — the year and the ``WEEK`` token both sit in the measured
    header band, and the WEEK token is the line's last or one short token in the digit cell follows
    it (a mangled glyph like "a", or a cut "1]") — so a news line that merely reads ``2026. WEEK OF
    FOOTBALL`` is not a week header. `read_header` sends the frame to the header band first; when
    the band cannot prove a digit this year is the unproven WEEK header `_verify_loaded` stops on,
    never the None it used to accept against any save.
    """
    if frame is None:
        return None
    width, height = header_band._frame_dimensions(frame)
    groups = {}
    for word in getattr(frame, "words", None) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    if width and height and groups:
        for line in groups.values():
            ordered = sorted(line, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
            for index, word in enumerate(ordered):
                text = str(word.get("text") or "").strip().upper()
                try:
                    bx, by = float(word["box"][0]), float(word["box"][1])
                except (KeyError, IndexError, TypeError, ValueError):
                    continue
                if not (0.10 <= by / height <= 0.23 and bx / width <= 0.18):
                    continue
                glued = re.fullmatch(r"(20\d\d)[.:,]?WEEK\S*", text)
                if glued:
                    # OCR glued the year and the WEEK token into one word (`2028:WEEKU`,
                    # `2027:WEEK`, both real hub frames): the same unproven header.
                    tail = ordered[index + 1:]
                    if len(tail) > 1 or (tail and len(str(tail[0].get("text") or "").strip()) > 2):
                        continue
                    return int(glued.group(1))
                if not re.fullmatch(r"20\d\d[.:,]?", text):
                    continue
                if index + 1 >= len(ordered):
                    continue
                after = str(ordered[index + 1].get("text") or "").strip().upper()
                if not (after.startswith("WEEK") or _WEEK_SHORT.fullmatch(after)):
                    continue
                try:
                    wy = float(ordered[index + 1]["box"][1])
                except (KeyError, IndexError, TypeError, ValueError):
                    continue
                if not 0.10 <= wy / height <= 0.23:
                    continue
                tail = ordered[index + 2:]
                if len(tail) > 1 or (tail and len(str(tail[0].get("text") or "").strip()) > 2):
                    continue                  # a sentence after WEEK, or OCR read the digit
                return int(text[:4])
        return None
    # A frame with no words or no PNG: the OCR lines are all there is (the audit's repro frames).
    for line in getattr(frame, "lines", None) or []:
        m = _WEEK_LIKE.search(str(line).upper())
        if not m:
            continue
        rest = (m.group(3) or "").strip()
        if not rest:
            return int(m.group(1))
        tokens = rest.split()
        if len(tokens) == 1 and (len(tokens[0]) == 1 or not tokens[0].isalpha()):
            return int(m.group(1))
    return None


def _yearless_week_header(frame):
    """(week word, digit word, glued) for a header band whose WEEK line OCR read without its year.

    Covers the shapes audit-c1 measured on 247 real regular-season frames (M-4342 Y1): a header
    line OCR read as a lone `WEEK…` word — `WEEK3`/`WEEK9` (46), `WEEK 99` (26), `WEEKS` (23),
    `WEEK99` (23), `WEEKII` (22), `WEEK 9` (19), `WEEK l]` (15), `WEEK I` (5), `WEEKI` (4),
    `WEEK a` (64) — with no year word at all. `read_header` used to return None for every one,
    and `_verify_loaded` read None as "no header on screen" and accepted a save at **any** week
    (36 of 36 wrong saves). The header is a regular-season WEEK header whose year and digit both
    failed, so it is handed back as `{WEEK, week or None}`, never None.

    Only the header's own line qualifies: the word starts with `WEEK`, is first on its line,
    sits in the measured header band (`0.10 <= y/H <= 0.23`, `x/W <= 0.25`), is drawn in capitals
    (a mixed-case `WeekType` is a UI label, never the header), and has at most one short token
    after it. `WEEKLY` is the hub title, and a **bare** `WEEK` is the BYE WEEK / DIVISIONAL WEEK
    header, so neither is read here. A year-led line is the band's own path, not this one.

    `glued` is true when OCR glued the digit into the WEEK word (`WEEK3`, `WEEKS`, `WEEKII`): the
    digit cell is inside the token, so its pixels are never read — the week stays None and the
    caller stops rather than inventing one. When a separate token sits in the digit cell
    (`WEEK a`, `WEEK 99`, `WEEK l]`), that token's box bounds the band's crop and the digits come
    from the frame's own pixels — never from the OCR token.

    **The year is read from the band too** (JR's decision, 2026-12-10, audit-c1 M-4391 R1): the
    4-digit cell left of this word is on screen even when OCR dropped the year word, and
    `read_header` reads it with `header_band.year_from_band`. A cell it cannot prove leaves the
    header unproven, so a save at the same week of another season stops rather than loading."""
    if frame is None:
        return None
    width, height = header_band._frame_dimensions(frame)
    groups = {}
    for word in getattr(frame, "words", None) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    if not width or not height or not groups:
        return None
    for line in groups.values():
        ordered = sorted(line, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        if not ordered:
            continue
        first = ordered[0]
        text = str(first.get("text") or "").strip()
        up = text.upper()
        if not up.startswith("WEEK") or up.startswith("WEEKLY"):
            continue
        if text != up:
            continue                      # the header is drawn in capitals; `WeekType` is UI text
        try:
            bx, by = float(first["box"][0]), float(first["box"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if not (0.10 <= by / height <= 0.23 and bx / width <= 0.25):
            continue
        tail = ordered[1:]
        if any(re.fullmatch(r"20\d\d[.:,]?", str(w.get("text") or "").strip()) for w in tail):
            return None                   # a year-led header is `read_band_header`'s own
        if len(tail) > 1:
            continue                      # a sentence after WEEK is not the header
        digit_word = None
        if tail:
            token = str(tail[0].get("text") or "").strip()
            if len(token) > 2 or token.upper().startswith("WEEK"):
                continue
            digit_word = tail[0]
        glued = len(up) > len("WEEK")
        if not glued and digit_word is None:
            continue                      # a bare WEEK is BYE WEEK / DIVISIONAL WEEK
        return first, digit_word, glued
    return None


def read_header(frame):
    """The hub header as {"year", "phase", "week"}: phase "WEEK" with week N for the regular
    season ("2026. WEEK 1"), else the header's words (e.g. "WILD CARD") and week None.
    None when no header is on screen. Never trust other numbers from OCR.

    The lone week digit is the first thing Windows OCR drops from this header (P8-12 LV1: 1 of 6
    looks in L1, 0 of 10 across L3/L3b/L3c on 2026-11-13), so when the lines carry the year and
    `WEEK` but no digit word, the digit is read from the frame's own header band
    (`header_band.read_band_header`: the crop right of the WEEK word, matched against Madden's
    numeral templates). It is a fallback only — a digit OCR did read is believed unchanged, and
    `_WEEK_RE` is not widened, so a number that is not the week is never taken for it.

    **The year is proved from the pixels on this path too** (JR's 2026-12-10 decision, audit-c1
    M-4403 R1-b): when the line OCR read carries its year word, the drawn year wins wherever
    `header_band.drawn_year` can read the cell — 153 corpus frames are corrected (103 draw 2026
    and read `2028:`, 50 draw 2027 and read `2021:`), all checked by eye. A real frame (its PNG
    exists) whose year cell cannot be read is left **unproven** — `week: None` — rather than
    loaded on the OCR year (JR's R1-b ruling, audit-c1 M-4413 F3); a frame with no PNG (a dry-run
    fake or an offline replay) keeps the OCR year. **The week from a misread line is not trusted
    either** (audit-c1 M-4413 F1): when the drawn year differs from the OCR year, the OCR week is
    kept only if the band's own pixels read the same week, otherwise the header is unproven.

    A week header whose digit OCR dropped or replaced and whose band read also fails is handed
    back as {"phase": "WEEK", "week": None}, never None (audit-c1 M-4342 N2): None means "no
    header on screen" and `_verify_loaded` accepted it against any save, so 274 real frames with
    a bare `2026: WEEK`, `WEEK/`, `WEEK]`, `WEEKU` or `WEEKS` line would load the wrong week. The
    unproven WEEK header is what `_verify_loaded` stops on.

    Two orders keep that fallback from reading a frame that is not the header (audit M-1395 LV1):

    * A frame carrying the sim overlay (`Simulating 2026 Regular Season Week 17`) is no read at
      all. The overlay draws its own year and ``Week`` over a hub that is mid-transition, and
      the audit's fix read the overlay's digits — a week-17→18 advance came back as 17 and the
      season stopped Stuck. The caller waits for the next settled look.
    * The band runs only after `_PHASE_RE` has found no phase of its own, so a postseason header
      (``2026: WILDCARD``) is never re-read as a regular-season week; and it runs before the
      year-less phase-word guess, because a hub frame's news card can hold the word ``WILDCARD``
      while its own header is ``2026. WEEK`` (the 2026-11-12 week-18 hub did)."""
    if frame is None:
        return None
    if header_band.overlay(frame):
        return None               # the sim overlay's sentence is not this hub's header (LV1)
    glued = header_band.read_glued_header(frame)
    if glued is not None:
        # The whole header arrived as one word (`2027:WEEK6` for a drawn `2027: WEEK 5`, four looks
        # on both backends, 2026-12-10). `_WEEK_RE` below matches it and would take OCR's glued
        # digit, which is the one measured wrong (5 read as 6), so the glued read comes first and
        # answers from the token's own cells: proved, or an unproven WEEK header. (M-4427)
        return glued
    carried = header_band.read_carried_header(frame)
    if carried is not None:
        # `2027:` then `WEEKII` - `WEEK` with its two digits drawn inside the token (a drawn 13
        # reads the same). `_WEEK_RE` would translate `II` to 11, so the week comes from the
        # pixels right of the `WEEK` letters instead. Proved, or unproven. (M-4427)
        return carried
    truncated_year = None
    for line in frame.lines:
        up = str(line).upper()
        m = _WEEK_RE.search(up)
        if m and _WEEK_TRUNCATED.search(up):
            # "2027: WEEK 1]" is OCR's cut two-digit week (M-4299), never a confident week 1: the
            # header band reads the digit cell's own pixels below. A band that cannot read leaves
            # the line a **WEEK header with no digit** (audit-cp M-4316 F3), never None — None is
            # what `_verify_loaded` accepted against any save. The same frame's truncated token
            # cannot also be the answer.
            if truncated_year is None:
                truncated_year = int(m.group(1))
            continue
        if m:
            digits = m.group(2).translate(str.maketrans({"I": "1", "L": "1", "|": "1", "!": "1", "O": "0"}))
            if digits.isdigit():
                year = int(m.group(1))
                week = int(digits)
                drawn = header_band.drawn_year(frame)
                if drawn is None:
                    # JR's R1-b ruling (2026-12-10, audit-c1 M-4403/M-4413 F3): a week read whose
                    # year the pixels cannot prove leaves the header unproven, so `_verify_loaded`
                    # stops. It covers the 469 real frames whose year cell does not read (the
                    # audit's own count leaves out the 509 candidate reads with no PNG). A frame
                    # whose PNG is missing is not a live look — a dry-run fake, an offline replay
                    # or a frame saved without its picture — and keeps the OCR year the colon path
                    # falls back to.
                    png = getattr(frame, "png", None)
                    if png and header_band.has_picture(frame):
                        week = None
                elif drawn != year:
                    # The same line's year word was misread, so its week digit cannot be trusted
                    # either (audit-c1 M-4413 F1): 54 corpus frames draw W9/W15/W16/W3 and OCR
                    # read both year and week wrong, and keeping the OCR week let them accept a
                    # wrong-week save from the same season on both tile states. The band's own
                    # digits are the only second signal; where it reads nothing or another week
                    # the read is unproven (None) and the caller stops. It is used only to
                    # refuse — a band read never settles a two-digit disagreement (M-4299).
                    if header_band.reread_week_digits(frame) != week:
                        week = None
                    year = drawn
                else:
                    # A drawn year that agrees with OCR does not prove the digit beside it
                    # (audit-c1 M-4441 F3, the live `2028: WEEK 16` read as WEEK 18): the band
                    # reread is the second signal on **every** path that returns an OCR week, so
                    # a band that reads a different week leaves the header unproven and the
                    # caller stops. A band that reads nothing refuses nothing — it is no read, not
                    # a disagreement — and a band read never *settles* a two-digit week (M-4299).
                    reread = header_band.reread_week_digits(frame)
                    if reread is not None and reread != week:
                        week = None
                return {"year": year, "phase": "WEEK", "week": week}
    positioned = _header_position_line(frame)
    for line in frame.lines:
        m = _PHASE_RE.search(str(line).upper())
        if m:
            phase = norm(m.group(2))
            if phase.startswith("WEEK") or (
                    _WEEK_SHORT.fullmatch(phase)
                    and _short_week_header_position(frame, positioned.get(norm(line)))):
                # A regular-season header whose digit OCR mangled into a word or glyph
                # ("2026: WEEK a", live week 4, M-1790; "2027: WEEKI]" / "WEEKl", M-4316 F3) is
                # not a phase of its own. Never hand back a phase named WEEKI: `_headers_agree`
                # would compare it against a WEEK save as two different phases and accept any
                # week. The band reads the digit's own cell below; with no cell read the line is
                # a WEEK header with no week rather than no header at all (M-4342 N2).
                # OCR's three-letter `WEK` is the same week word only in the hub header's own
                # measured band (M-4878); anywhere else it stays the parent's own phase read.
                continue
            return {"year": int(m.group(1)), "phase": phase, "week": None}
    band = header_band.read_band_header(frame)
    if band:
        return band               # the header line's own digit, from the frame's pixels
    if truncated_year is not None:
        # The line is a regular-season week header whose digit OCR truncated. Nothing on the frame
        # proves the week, so say exactly that: a WEEK phase with no week. `_verify_loaded` treats
        # it as unproven and stops (audit-cp M-4316 F3).
        return {"year": truncated_year, "phase": "WEEK", "week": None}
    weekless_year = _weekless_header_year(frame)
    if weekless_year is not None:
        # A bare `2026: WEEK` / `WEEK/` / `WEEK]` / `WEEKU` / `WEEKS` header whose digit the CPU
        # backend dropped or replaced (216 / 26 / 21 / 8 / 3 real frames, audit-c1 M-4342 N2).
        # None here used to mean "no header" and `_verify_loaded` accepted it at any week; a WEEK
        # header with no week is unproven, so it stops.
        return {"year": weekless_year, "phase": "WEEK", "week": None}
    yearless = _yearless_week_header(frame)
    if yearless is not None:
        # A header line OCR read without its year word at all (`WEEK3`, `WEEK a`, `WEEK l]`,
        # `WEEKS`, …): 247 real regular-season frames that `read_header` returned None for, and
        # `_verify_loaded` accepted a wrong save at any week (36 of 36) because None means "no
        # header" (M-4342 Y1). It is a WEEK header: the week comes from the band's own pixels where
        # a separate digit token bounds the cell (never the OCR digit), and so does the year (JR's
        # decision, 2026-12-10, audit-c1 M-4391 R1) — the 4-digit cell left of `WEEK`. A year the
        # band cannot prove leaves the header unproven, so a wrong season at the same week stops
        # instead of being accepted (`032218/0004` drew 2026 WEEK 4 and accepted a 2028 WEEK 4 save).
        week_word, digit_word, glued = yearless
        year = header_band.year_from_band(getattr(frame, "png", None), week_word["box"])
        week = None
        if not glued and year is not None:
            week = header_band.digits_from_band(
                getattr(frame, "png", None), week_word["box"], week_word["box"],
                digit_box=digit_word["box"] if digit_word is not None else None)
        return {"year": year, "phase": "WEEK", "week": week}
    # The postseason/offseason header may carry no year ("WILDCARD WEEK", "STAFF WEEK"). Match
    # whole tokens at the start of a short line, so a "RE-SIGNING?" card is not read as RE-SIGN.
    # A frame that also carries a year-less `WEEK n` line is a regular-season hub, and a bare round
    # word on it is a card, not the header: the live week-18 hub's news card says "WILDCARD" beside
    # its own "WEEK 18", and reading that as the round made a week-18 late sim look like the
    # WILDCARD-week hub (audit-cp M-3157 R2). There only `<ROUND> WEEK` — the header line's own
    # shape — names the round; a bare round word is no read at all.
    week_line = any(_WEEK_N_RE.search(norm(line)) for line in frame.lines)
    ambiguous = len(_phase_label_names(frame)) >= 2
    width, height = header_band._frame_dimensions(frame)
    gated = bool(width and height and positioned)
    for word in PHASE_WORDS:
        wanted = word.replace("-", " ").split()
        for line in frame.lines:
            u = norm(line)
            if len(u.split()) > 4:
                continue
            tokens = u.replace("-", " ").split()
            if len(tokens) >= len(wanted) and tokens[:len(wanted)] == wanted:
                if week_line and len(tokens) == len(wanted):
                    continue
                phase = "STAFF" if word == "STAFF WEEK" else word
                if ambiguous:
                    continue      # a stage tile or a card, not the hub's own header
                if gated and not _in_header_position(frame, positioned.get(u)):
                    continue      # a strip across the page, not the hub's header (M-4474 N3)
                return {"year": None, "phase": phase, "week": None}
    return None


def _phase_label_names(frame):
    """The distinct phase words drawn as short lines on the frame, read from its word boxes.

    A postseason/offseason hub draws the season's remaining stages side by side as tiles
    (`NFCCHAMP | PRO BOWL | SUPERBOWL | STAFF WEEK | RE-SIGN WEEK`) and a news card can carry a
    round's name in a sentence, so more than one phase word on a frame means none of them can be
    trusted as the hub's own header. orchestrator-19's M-4450 is exactly that: the RPLY week_13
    walk logged PRO BOWL → RE-SIGN while the hub was on the Super Bowl week (`SUPERBOWL` OCR'd
    glued, and the strip's `RE-SIGN WEEK` tile was read as the header), so the walk ended the
    season one stop early and the offseason loop simmed the Super Bowl. With no single label the
    phase comes from the save's own stop, never from a tile. Frames without word boxes return an
    empty set, so the plain line loop keeps working for them."""
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    names = set()
    for words in groups.values():
        ordered = sorted(words, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        if _in_header_position(frame, ordered):
            continue        # the hub's own header line is not a competing label (M-4474 N3)
        tokens = norm(" ".join(str(w.get("text") or "") for w in ordered)).replace("-", " ").split()
        if not tokens or len(tokens) > 4:
            continue
        for word in PHASE_WORDS:
            wanted = word.replace("-", " ").split()
            if tokens[:len(wanted)] == wanted or (
                    len(tokens) <= len(wanted) and "".join(tokens) == "".join(wanted)):
                names.add("STAFF" if word == "STAFF WEEK" else word)
                break
    return names


def _header_position_line(frame):
    """A map from each OCR line's normalised text to its words, sorted left to right.

    Built from the frame's own word boxes so a phase read can be checked against the hub header's
    measured position. Empty for a frame without boxes (a synthetic no-PNG frame), where the plain
    line loop keeps working as before."""
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    out = {}
    for words in groups.values():
        ordered = sorted(words, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        out.setdefault(norm(" ".join(str(w.get("text") or "") for w in ordered)), ordered)
    return out


def _in_header_position(frame, words):
    """True when a line's first word sits in the hub header's own measured box (M-4474 N3).

    The header is drawn at the top left — `0.10 <= y/H <= 0.26` and `x/W <= 0.18`, the measured
    header row of the corpus's two capture layouts (the 1080 px look puts it at 0.156, the taller
    one at 0.235) and the same left gate `header_band._header_words` uses — while a
    postseason/offseason hub draws the season's remaining stages as a strip across the page
    (`NFCCHAMP | PRO BOWL | SUPERBOWL | STAFF WEEK | RE-SIGN WEEK`), measured at x/W 0.29 and
    further right. A phase word anywhere else is a tile or a card, never the hub's own header, so
    it must not name the season's phase (the RPLY walk logged PRO BOWL → RE-SIGN on the Super Bowl
    week and ended the season one stop early). A frame whose geometry is unknown (no picture and
    no size) is not gated, so the offline line-only fixtures keep their read."""
    width, height = header_band._frame_dimensions(frame)
    if not width or not height or not words:
        return False
    try:
        bx, by = float(words[0]["box"][0]), float(words[0]["box"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    return 0.10 <= by / height <= 0.26 and bx / width <= 0.18


def _short_week_header_position(frame, words):
    """True when a `WEK` line's year word sits in the header band's own measured box (M-4878).

    The three-letter `WEK` is the hub's own week word only where the band's readers look for it
    (`header_band._anchor_words` / `_header_words`: `0.10 <= y/H <= 0.23`, `x/W <= 0.18`). The
    stricter band gate is on purpose here: a `WEK` the band refuses must keep the caller's own
    phase read, never fall through to "no header" (which `_verify_loaded` accepts against any
    save). A frame with no geometry keeps the parent's read."""
    width, height = header_band._frame_dimensions(frame)
    if not width or not height or not words:
        return False
    try:
        bx, by = float(words[0]["box"][0]), float(words[0]["box"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    return 0.10 <= by / height <= 0.23 and bx / width <= 0.18


def _week_header_unread(head):
    """True when a header read names a regular-season week but carries no week digit.

    `read_header` hands back ``{"phase": "WEEK", "week": None}`` when OCR dropped the digit and
    the band could not prove it (audit-cp M-4316 F3, audit-c1 M-4342 N2). That is not a bye week
    and not "no header": the frame IS a week header, so a caller that compares or counts weeks
    must treat it as unread — `_week_now` retries it, `_done` never compares it, and `sim_season`
    falls back to the save's own week instead of raising (audit-c1 M-4342 N1).
    """
    return (isinstance(head, dict) and head.get("phase") == "WEEK"
            and not isinstance(head.get("week"), int))


def _proven_head(head):
    """`head`, or None when it is a WEEK header whose digit did not read.

    Receipts name a stop; a `WEEK None` from an unread digit is not a stop, so the save's own
    header stands in for it (audit-c1 M-4342 L3)."""
    return None if _week_header_unread(head) else head


def read_game_clock(frame):
    """The game clock off the scorebug's OCR: {"quarter": 1-4 | "OT", "seconds": s}, or None.

    Delegated to `screens.extract_clock` (PILOT_STEP_ADVANCE_PLAN U2/U3), which reads both
    layouts in one place: a line like "1st 10:21" or one row's "2nd" beside "2:54" (S-1's pause
    frame), and the stacked `HudFranchiseNative` scorebug where "7:42" sits above "1ST" with the
    centres aligned — the frame that used to read None and abort a half. The play clock (":40")
    is never a time, OCR digits are not guessed at, and rows in the bottom Broadcast Ticker are
    another game's clock (F12), so an unreadable scorebug reads None and the caller stops.

    This keeps its own `{"quarter", "seconds"}` contract — `quarter` is the number 1-4 or "OT" —
    while `extract_clock` also carries the on-screen word, the "M:SS" text and its `source`.
    """
    if frame is None:
        return None
    read = extract_clock(frame)
    if not read:
        return None
    quarter = read.get("quarter_num")
    seconds = read.get("seconds")
    if quarter is None or seconds is None:
        return None
    return {"quarter": quarter if quarter == "OT" else int(quarter), "seconds": int(seconds)}


def parse_target(to):
    """'week N' -> ("week", N); 'regular-season-end' / 'playoffs-end' -> (that, None)."""
    t = " ".join(str(to or "").strip().lower().replace("_", "-").split())
    m = re.fullmatch(r"(?:week|wk)\s*-?\s*(\d{1,2})", t)
    if m:
        if not 1 <= int(m.group(1)) <= 18:
            raise ValueError(f"week {m.group(1)} isn't a regular-season week (1-18)")
        return ("week", int(m.group(1)))
    if t in ("regular-season-end", "regular-season", "season-end"):
        return ("regular-season-end", None)
    if t in ("playoffs-end", "playoffs", "postseason-end"):
        return ("playoffs-end", None)
    raise ValueError(f"--to must be 'week N', 'regular-season-end' or 'playoffs-end', not {to!r}")


@contextlib.contextmanager
def patience(pilot, seconds, poll):
    """Let UNKNOWN frames (loading, sim progress) go on for `seconds` before an Unknown stop.

    The budget is **time**, not looks (audit-c1 L2): `Pilot`'s `unknown_budget_s` counts wall time
    from the first UNKNOWN of the run, so an animated load whose `idle` ends early cannot spend a
    60 s patience in ~31 s. A stand-in pilot without the attribute keeps the old look count."""
    old = pilot.unknown_limit
    pilot.unknown_limit = max(old, int(seconds / max(poll, 0.1)) + 2)
    had_budget = hasattr(pilot, "unknown_budget_s")
    old_budget = getattr(pilot, "unknown_budget_s", None)
    if had_budget:
        pilot.unknown_budget_s = float(seconds)
        pilot.unknown_budget_since = None
    try:
        yield
    finally:
        pilot.unknown_limit = old
        if had_budget:
            pilot.unknown_budget_s = old_budget
            pilot.unknown_budget_since = None


def _send(pilot, message, ok):
    if getattr(pilot, "dry_run", False):
        print(f"[dry-run] notice (not sent): {message}", flush=True)
        return
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import pipeline.notify as pn
        pn.notify(message, title="Madden pilot", priority="default" if ok else "high",
                  tags=("white_check_mark",) if ok else ("warning",))
    except Exception as e:  # a notice never hides the result
        print(f"[pilot] notice not sent: {e}", flush=True)


def _summary(name, result):
    st = result.get("status")
    bits = [f"{name}: {st}"]
    if result.get("machine"):
        # Which box this ran on: a second box's run must be told apart in the alert too.
        bits.append(f"machine {result['machine']}")
    for k in ("why", "reason", "save", "season", "weeks_simmed", "end_week", "stopped_because", "pack", "dst",
              "check", "route", "launch_route", "minutes", "to", "screen"):
        if result.get(k) not in (None, "", []):
            bits.append(f"{k} {result[k]}")
    summary = result.get("preflight") or {}
    if summary:
        # A healthy start is recorded as well as a refusal (M-1843): the checks and their answers
        # ride on result.json, and this one line says what the machine looked like.
        if summary.get("skipped"):
            bits.append(f"preflight skipped ({summary['skipped']})")
        elif summary.get("ok"):
            bits.append(f"preflight ok ({len(summary.get('checks') or [])} checks)")
        else:
            failed = [c for c in (summary.get("checks") or []) if c.get("answer") == "refused"]
            bits.append(f"preflight refused at {(failed[-1] if failed else {}).get('check', '?')}")
    if result.get("next"):
        bits.append(f"next: {result['next']}")
    if result.get("screenshot"):
        bits.append(str(result["screenshot"]))
    return "\n".join(bits)


def job(name):
    """Wraps a job: times it, turns a PilotStop into status 'stopped', writes result.json
    and sends the ntfy summary."""
    def deco(fn):
        @functools.wraps(fn)
        def run(pilot, *args, **kwargs):
            t0 = time.monotonic()
            started = datetime.datetime.now().isoformat(timespec="seconds")
            progress = {"started": started}
            try:
                result = fn(pilot, *args, progress=progress, **kwargs)
            except PilotStop as e:
                safety = e.kind == Forbidden.kind or bool(e.info.get("safety"))
                if getattr(pilot, "handback_stops", False) and not safety:
                    # A stepped run's batch mode (`--step`/`--resume`/`--auto`, D4=A): a screen
                    # the route will not press through is a hand-back, not a crash — spend no
                    # more keys, write handback.json and report exit 2 so the agent resumes. A
                    # safety stop still stops (MED-1: `_verify_loaded`'s wrong-save refusal is a
                    # `Stuck` with `safety=True`, so it stays a stop).
                    #
                    # An `--auto` run dir is NOT resumable in place (M-1349 MED-5, JR 2026-11-13):
                    # its steps/ hold the evidence frames, and `step-start` refuses a used dir.
                    # The hand-back therefore names a FRESH --run-dir and says why.
                    payload = _boot_handback(pilot, e, job=name, mode=name,
                                             next_text=_STEP_HANDBACK_NEXT,
                                             resume=(f"{name} --auto --run-dir <fresh dir>  (an "
                                                     f"--auto or stepped run dir is not resumable in "
                                                     f"place: {pilot.run_dir} already holds its "
                                                     f"steps; pass a new --run-dir, or `step-start "
                                                     f"--mode {name} --save <save> --run-dir <fresh "
                                                     f"dir>` and drive it with step-do)"))
                    result = {**progress, **payload}
                else:
                    result = {**progress, "status": "stopped", "kind": e.kind, "reason": e.reason,
                              "screen": e.info.get("screen"), "screenshot": e.info.get("screenshot")}
                    if e.info.get("launch_diagnosis"):
                        # `launch` has no hand-back path: a launch that never got a window still
                        # says what EA's own log said (M-1783).
                        result["launch_diagnosis"] = e.info["launch_diagnosis"]
                    for key in ("launch_stall", "load_stall", "cover", "back_recoveries"):
                        # The same rule for the "the launch was given up early" stops (M-1838,
                        # M-1865 Scope C) and for a foreign window covering the game (M-1905
                        # FINDING 1, builder-46): `launch` reports the stop, so its evidence rides
                        # on it.
                        if e.info.get(key):
                            result[key] = e.info[key]
                    if getattr(pilot, "week_recoveries", None):
                        # The advance's week read and branch, even when the retry then stalled
                        # (M-3112 F7, JR M-3116 point 4).
                        result["week_recoveries"] = pilot.week_recoveries
                    if e.info.get("launch_stall"):
                        # A stalled launch is the one launch that ends before any pack was proven
                        # applied: `applied` is recorded as null rather than left off, so the
                        # receipt says "nothing was applied" as plainly as the stop's text does
                        # (M-2614 read its own `applied: null`; MADDEN_FAILURES.md §6 item 3).
                        result.setdefault("applied", None)
                        result.setdefault("applied_verified", False)
            except BaseException:
                # A crash — not a stop — after the run got past the guard still wrote the clone
                # (the AUTOSAVE copy happens before anything is pressed): record it as `crashed`,
                # or the next legitimate run is refused for a change this run made (M-2160 F2).
                # `_finish_save_sha` is safe here: it only touches the registry and the receipt.
                _finish_save_sha(pilot, {"job": name, "status": "crashed", "started": started,
                                         "minutes": round((time.monotonic() - t0) / 60, 2),
                                         "run_dir": str(getattr(pilot, "run_dir", ""))})
                raise
            result = {"job": name, "machine": pilot_machine(pilot), **result, "started": started,
                      "minutes": round((time.monotonic() - t0) / 60, 2),
                      "run_dir": str(pilot.run_dir)}
            if getattr(pilot, "tile_aliases", None):
                # The tile readings the walk had to resolve (`M-3085`): the receipt says which
                # tile was matched through which reading, rather than leaving it to the steps.
                result["tile_aliases"] = pilot.tile_aliases
            if getattr(pilot, "back_recoveries", None):
                # Every Back spent on a screen that would not clear, and the advance's week branch
                # when one was taken (M-3112 F7): a run that leaned on a recovery says so.
                result["back_recoveries"] = pilot.back_recoveries
            if getattr(pilot, "week_recoveries", None):
                result["week_recoveries"] = pilot.week_recoveries
            _finish_save_sha(pilot, result)
            if getattr(pilot, "dry_run", False):
                result["dry_run"] = True
            Path(pilot.run_dir).mkdir(parents=True, exist_ok=True)
            (Path(pilot.run_dir) / "result.json").write_text(json.dumps(result, indent=1, default=str))
            _send(pilot, _summary(name, result), result["status"] in ("ok", "pass"))
            return result
        return run
    return deco


def _refuse(why, **extra):
    return {"status": "refused", "why": why, **extra}


def save_name_refusal(save, managed=False, verb="simmed"):
    """Why `save` may not be driven, or None when it may (CLOSE_OUT_CHECKLIST P7-00e).

    Two save classes only:
      CAREER-TUNE-*  disposable tuning clones, always allowed — the class the pilot exists for;
      CAREER-MU*     the canonical franchise's managed saves, allowed only with `managed`
                     (`sim-season --managed`), because driving the real franchise is a decision
                     the caller has to state.
    Every other name is refused with or without the flag, and CAREER-MUBASE is refused even with
    `managed`: it is the hash-pinned baseline (data/baselines/CAREER-MUBASE.sha256) and must never
    be simulated (P7-00a)."""
    upper = str(save or "").upper()
    if save and _valid_save_name(save):
        if upper.startswith(TUNE_SAVE_PREFIX):
            return None
        if upper.startswith(MANAGED_SAVE_PREFIX):
            if not managed:
                return (f"{save} is a managed save: it is {verb} only with --managed "
                        f"({TUNE_SAVE_PREFIX}* stays for disposable clones)")
            if upper.startswith(PINNED_BASELINE_SAVE):
                return (f"{PINNED_BASELINE_SAVE} is the pinned baseline and is never {verb}, "
                        f"not even with --managed (P7-00a)")
            return None
    allowed = f"{TUNE_SAVE_PREFIX}* or {MANAGED_SAVE_PREFIX}*" if managed else f"{TUNE_SAVE_PREFIX}*"
    return f"only {allowed} saves are {verb}, not {save!r}"


def _allow_tile(pilot, tile):
    """Let CURRENT FRANCHISES confirm exactly `tile` for this run, and nothing else.

    The catalog permits only TUNE-* tiles. Two jobs drive a save outside that class by design: the
    catch-up (the real franchise) and `sim-season --managed` (the canonical one), so each allows its
    own tile here. `_walk_to_tile` still stops on any other tile's border."""
    pilot.policy.setdefault("FRANCHISE_LIST", [])
    if tile not in pilot.policy["FRANCHISE_LIST"]:
        pilot.policy["FRANCHISE_LIST"].append(tile)
    return tile


# ---------------------------------------------------------------------- the clone's sha guard
# JR, 2026-11-19 (M-2113 decision 7): a CAREER-TUNE-* clone's own sha256 is a guard. Every job
# that names a TUNE save records the clone's sha256 on its receipt (`save_sha256`), and a run
# against a clone that no longer hashes to what the last run left is refused with both hashes
# named, because something other than a pilot run wrote it — another session, a hand copy, an
# interrupted write. `--allow-changed-save` is the debug escape and is recorded when it is used.
# The clone's `-AUTOSAVE` pair is not the guard: it is rewritten by every advance, so it cannot
# tell one session's run from another's. One hash per run before anything is launched or pressed,
# and a second only for a run that may have written the named save, to record what it left.
SAVE_SHAS_ENV = "MU_PILOT_SAVE_SHAS"
SAVE_SHAS_NAME = ".save_shas.json"
SHA256_RE = re.compile(r"[0-9a-f]{64}")


class SaveShasError(RuntimeError):
    """The clone-sha registry exists but cannot be read as a registry (missing is not an error)."""


class SaveShaForeignChange(SaveShasError):
    """A sanctioned writer found the registry naming another sha than the clone it started from.

    The registry is left alone (the evidence of the foreign write is the old record, and the next
    pilot job still refuses that change); the writer reports `expected` (the sha it read before its
    own write) and `found` (the sha the registry recorded) on its receipt (audit-10 M-2214 N1)."""

    def __init__(self, save, expected, found, registry=None):
        self.save, self.expected, self.found = save, expected, found
        message = (f"{save}: the clone-sha registry records sha256 {found}, but this write started "
                   f"from {expected}: something other than this writer changed the clone before it "
                   f"ran, so nothing is recorded and the next job still refuses that change")
        if registry is not None:
            message += f" (registry {registry})"
        super().__init__(message)


def save_shas_path(run_dir=None):
    """Where the pilot records each TUNE clone's last observed sha256, across CLI processes.

    It sits beside `.loaded_franchise.json` in `data/pilot_runs/`; `MU_PILOT_SAVE_SHAS` overrides
    it. Under pytest it is the run dir's own file instead, so one test's record can never be read
    by the next test in the same session (the tests that need it across runs set the variable)."""
    override = os.environ.get(SAVE_SHAS_ENV)
    if override:
        return Path(override)
    if win.under_test():
        if run_dir is not None:
            return Path(run_dir) / SAVE_SHAS_NAME
        # A sanctioned writer (the league office, the season loop, `facescan_build save`) records
        # with no run dir of its own: a test must still never write the live registry.
        return Path(tempfile.gettempdir()) / f"mu_save_shas_test_{os.getpid()}.json"
    return ROOT / "data" / "pilot_runs" / SAVE_SHAS_NAME


def sha256_file(path, chunk=1 << 20):
    """The file's sha256, or None when it is not there or cannot be read."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(chunk), b""):
                h.update(block)
    except (OSError, TypeError):
        return None
    return h.hexdigest()


COPY_TMP_SUFFIX = ".mu-tmp"


class SaveCopyChanged(Exception):
    """The bytes copied differ from the bytes the decision was made on (T-22 F4)."""


def replace_with_copy(src, dest, *, expected_sha=None):
    """Copy `src` over `dest` through a temp file beside it, then `os.replace` (M-2214 N2).

    A copy in place truncates `dest` for as long as it runs, so a Ctrl-C — or any killed process —
    leaves a half-written clone, and the crash handler then records that prefix as what the run
    left (audit-10 M-2214 N2). Here the destination only ever holds the old file or the whole new
    one, and the hash a caller takes afterwards is the final file's. A failure before the rename
    removes the temp file; a `SIGKILL` can leave it, and it is never the clone.

    With `expected_sha`, the temp file's sha256 must equal it before `os.replace`: a copy whose
    bytes differ from the judged file (Madden rewrote the autosave between the decision and the
    copy) removes the temp file and raises `SaveCopyChanged`, leaving `dest` untouched."""
    src, dest = Path(src), Path(dest)
    tmp = dest.with_name(dest.name + COPY_TMP_SUFFIX)
    try:
        shutil.copy2(src, tmp)
        if expected_sha is not None:
            copied = _save_sha(tmp)
            if copied != expected_sha:
                raise SaveCopyChanged(
                    f"the autosave changed between the decision and the copy "
                    f"(judged sha256 {expected_sha}, copied {copied})")
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def read_save_shas(path):
    """The recorded {SAVE: {...}} registry; a file that is not there reads as empty.

    A file that is there and cannot be parsed — truncated by a killed writer, hand-edited, or not
    a registry at all — raises `SaveShasError` instead of reading as empty (audit-c1 M-2160 F3):
    empty would make every clone read `first`, and the next write would replace every other
    clone's record with the one it happened to hold."""
    target = Path(path)
    try:
        text = target.read_text()
    except FileNotFoundError:
        return {}
    except (OSError, TypeError) as e:
        raise SaveShasError(f"{target}: {e}") from e
    try:
        data = json.loads(text)
    except ValueError as e:
        raise SaveShasError(f"{target}: not valid JSON ({e})") from e
    why = _invalid_registry(data)
    if why:
        raise SaveShasError(f"{target}: {why}")
    return data


def _invalid_registry(data):
    """Why `data` is not a clone-sha registry, or None."""
    if not isinstance(data, dict):
        return "not a JSON object"
    for key, entry in data.items():
        if not isinstance(key, str) or not key:
            return "a key is not a save name"
        if not isinstance(entry, dict):
            return f"{key}: the entry is not an object"
        sha = entry.get("sha256")
        if sha is not None and not (isinstance(sha, str) and SHA256_RE.fullmatch(sha)):
            return f"{key}: sha256 is not a sha256 hex digest"
    return None


@contextlib.contextmanager
def _registry_lock(target):
    """One writer at a time on the registry (audit-c1 M-2160 F4): a lock file, never a daemon.

    `flock` on a sibling `.lock` file, so two pilot processes (or two threads of one) read, merge
    and replace the registry one after the other instead of each writing only the entries it read.
    Where `fcntl` does not exist the atomic replace still leaves a whole file, just not a merged
    one; the registry is never left half-written."""
    lock_path = Path(target).with_name(f".{Path(target).name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+")
    try:
        try:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        yield
    finally:
        try:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except (ImportError, OSError):
            pass
        handle.close()


def write_save_sha(path, save, sha, *, expect_before=None, **fields):
    """Record `save`'s sha256 atomically, keeping the other saves' entries.

    The read, the merge and the replace happen under the registry's lock, and a registry that
    cannot be read raises `SaveShasError` rather than being replaced by a file holding one entry:
    a write never replaces a file it could not read (audit-c1 M-2160 F3/F4).

    `expect_before` is a sanctioned writer's own pre-write sha (audit-10 M-2214 N1): when the
    registry already names this clone and its record is not `expect_before`, something else changed
    the clone before the writer ran, so nothing is written and `SaveShaForeignChange` names both
    shas. The check and the write are one critical section, so a racing writer cannot slip in
    between them. No record at all (a clone's first run) is still recorded."""
    if path is None or not save or not sha:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _registry_lock(target):
        data = read_save_shas(target)
        key = str(save).upper()
        recorded = (data.get(key) or {}).get("sha256")
        if expect_before is not None and recorded is not None and str(recorded) != str(expect_before):
            raise SaveShaForeignChange(save, expect_before, recorded, registry=str(target))
        data[key] = {
            "save": save, "sha256": sha,
            "time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            **fields,
        }
        tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
        tmp.replace(target)


def record_save_sha(save, save_path=None, *, registry=None, run_dir=None, status="ok",
                    job="sanctioned-writer", expect_before=None):
    """Re-record a CAREER-TUNE-* clone's sha after a writer Mu sanctions wrote it (JR D36).

    The league office's verified replacement and `facescan_build save` write a clone themselves, so
    the next pilot run must read `unchanged` instead of refusing a change nobody accounted for. Only
    the clone class is recorded — the managed `CAREER-MU*` saves are driven in place and are not
    guarded. Returns the sha recorded, or None when there is no clone file to hash (nothing was
    written, so nothing is recorded); a registry that cannot be read raises `SaveShasError` so the
    caller reports it and the next run refuses.

    `expect_before` is the sha the writer read from the clone **before** its own write (audit-10
    M-2214 N1). With it, the write is only recorded when the registry still names that same sha: a
    foreign change that landed first is not laundered into Mu's record, `SaveShaForeignChange`
    names the sha the writer expected and the one it found, and the next job still refuses it. A
    writer that passes nothing records unconditionally: the pilot's own wrapper knows the run it
    just drove is the change, `clone_save` writes a clone that is new, and `facescan_build save`
    writes an output clone of its own (`<save>-FACES`), whose record is its own key."""
    if not str(save or "").upper().startswith(TUNE_SAVE_PREFIX):
        return None
    path = Path(save_path) if save_path is not None else saves_dir() / str(save)
    sha = sha256_file(path)
    if sha is None:
        return None
    write_save_sha(registry if registry is not None else save_shas_path(run_dir), save, sha,
                   expect_before=expect_before, status=status, job=job,
                   run_dir=str(run_dir or ""))
    return sha


def clone_sha_state(pilot, save, save_path, save_shas=None, allow_changed_save=False):
    """Compare a TUNE clone's sha256 with the last run's, and queue the record for this run.

    Returns `(state, refusal)`. `state` carries the sha read before anything starts (`sha256`),
    the previous one (`previous`) and what the comparison came to (`answer`: `first`, `unchanged`
    or `changed`). A changed clone is a refusal naming both hashes unless `allow_changed_save`, in
    which case the state says the escape was used (`allowed`). A file that cannot be read (a dry
    run's empty folder, or a save the job's own "clone-save first" refusal already named) is
    `missing`: nothing to compare, so nothing is refused and nothing is recorded."""
    save = str(save or "")
    registry = Path(save_shas) if save_shas is not None else save_shas_path(
        getattr(pilot, "run_dir", None))
    sha = sha256_file(save_path)
    state = {"registry": str(registry), "path": str(save_path), "save": save, "sha256": sha,
             "previous": None, "answer": "missing", "allowed": False}
    if sha is None:
        return state, None
    try:
        recorded = read_save_shas(registry).get(save.upper()) or {}
    except SaveShasError as e:
        # Fail closed (M-2160 F3): a registry that can't be read is a refusal that names the file,
        # not an empty record that makes this clone `first` and wipes the others on the next write.
        state["answer"] = "unreadable"
        return state, (f"{save}: the clone-sha registry cannot be read ({e}). Nothing was "
                       f"written and nothing is recorded; fix or remove that file (or point "
                       f"{SAVE_SHAS_ENV} at another one) before running against a clone again")
    previous = recorded.get("sha256") if isinstance(recorded, dict) else None
    state["previous"] = previous
    if previous is None:
        state["answer"] = "first"
    elif str(previous) == sha:
        state["answer"] = "unchanged"
    else:
        state["answer"] = "changed"
        if recorded.get("run_dir") or recorded.get("time"):
            state["last_run"] = {k: recorded.get(k) for k in ("status", "job", "run_dir", "time")
                                 if recorded.get(k)}
        if not allow_changed_save:
            last = state.get("last_run") or {}
            left_by = ""
            if last.get("run_dir"):
                left_by = (f" (left by {last.get('time') or 'an earlier run'} in {last['run_dir']}"
                           f", status {last.get('status') or '?'})")
            return state, (f"{save} changed since its last recorded run{left_by}: sha256 "
                           f"{previous} -> {sha}. Something other than this pilot wrote the "
                           f"clone; check it, then pass --allow-changed-save to run against it "
                           f"anyway, or clone-save a fresh one")
        state["allowed"] = True
    # The run may go on: the wrapper records what it leaves (`_finish_save_sha`).
    try:
        pilot._save_sha_pending = {"state": state, "registry": registry, "save": save,
                                  "path": str(save_path)}
    except AttributeError:                 # a stub pilot without writable attributes
        pass
    return state, None


def _sha_receipt(state):
    """The sha fields a refusal carries (the wrapper adds them to a run that starts)."""
    return {"save_sha256": (state or {}).get("sha256"), "save_sha": state or {}}


def _guard_clone_sha(pilot, save, save_path, save_shas=None, allow_changed_save=False):
    """`clone_sha_state` for the jobs: None when the run may go on, else the refusal to return.

    Only `CAREER-TUNE-*` clones are guarded — the managed `CAREER-MU*` class is driven in place
    under its own rules (P7-00e) and is not a clone."""
    if not str(save or "").upper().startswith(TUNE_SAVE_PREFIX):
        return None
    state, why = clone_sha_state(pilot, save, save_path, save_shas=save_shas,
                                 allow_changed_save=allow_changed_save)
    if why:
        return _refuse(why, save=save, **_sha_receipt(state))
    return None


def _finish_save_sha(pilot, result):
    """Put the clone's sha on the receipt and record what the run left (the `job` wrapper's last step).

    A run that got past the guard records here, whatever it came to: the clone changed because the
    pilot drove it, and a stopped or handed-back run wrote it too (a stepped workflow continues on
    the same clone). A refusal never reaches the guard, and a dry run writes no clone, so neither
    records. The clone is hashed a second time here, which is cheap and only happens once."""
    pending = getattr(pilot, "_save_sha_pending", None)
    if not isinstance(pending, dict):
        return
    try:
        pilot._save_sha_pending = None
    except AttributeError:
        pass
    state = pending["state"]
    result["save_sha256"] = state.get("sha256")
    result["save_sha"] = state
    if getattr(pilot, "dry_run", False):
        state["recorded"] = False
        return
    after = sha256_file(pending["path"])
    if after is not None:
        state["after"] = after
        if after != state.get("sha256"):
            result["save_sha256_after"] = after
    try:
        write_save_sha(pending["registry"], pending["save"], after or state.get("sha256"),
                       status=result.get("status"), job=result.get("job"),
                       run_dir=str(getattr(pilot, "run_dir", "")))
    except SaveShasError as e:
        # The run happened; the record could not be written. Say so on the receipt and in the log
        # (the next run's guard reads the same file and refuses, naming it — M-2160 F3).
        state["recorded"] = False
        state["record_error"] = str(e)
        result["save_sha_error"] = str(e)
        print(f"[pilot] the clone-sha registry was not written: {e}", flush=True)
        return
    state["recorded"] = True


# ------------------------------------------------------------------------------- saves parking
# JR, 2026-11-13 (MADDEN_PILOT.md §5.1): boot-game should not have to FIND the save. If every other
# save is parked in a sibling folder, CURRENT FRANCHISES has one save to load, so a lost arrow or a
# stale tile cannot open the previous save. The parked folder is the home of the other saves while
# a run is in progress; the saves folder temporarily holds only the one being booted.
PARK_DIRNAME = "Mu Saves Parked"        # sibling of the saves folder
PARK_MANIFEST = "manifest.json"         # what was moved, with name/size/mtime and the target
PARK_RESTORED = "restored.json"         # the completion marker: a manifest without it is unrestored
RESTORE_CMD = "python3 -m tools.madden_pilot restore-saves"
# CURRENT FRANCHISES' own words, which are not tiles (the tiles themselves are save names).
LIST_PHRASES = frozenset({"CURRENT FRANCHISES", "CREATE NEW LEAGUE", "CREATE NEW FRANCHISE"})
# The footer every captured CURRENT FRANCHISES frame carries, along its bottom strip.
LIST_FOOTER = "ACCEPT DELETE BACK"
# The same phrases with OCR's spaces dropped: a real frame reads the create button "CREATENPWLEAGUE"
# (tests/fixtures/visual_mod_check/franchise_list_0087.json), which is not a save tile either.
LIST_COMPACT = frozenset(p.replace(" ", "") for p in LIST_PHRASES)


def park_root(folder=None):
    """The sibling folder that holds every save a park moved out of the saves folder."""
    return (Path(folder) if folder else saves_dir()).parent / PARK_DIRNAME


def _unrestored(park_dir):
    return (Path(park_dir) / PARK_MANIFEST).is_file() and not (Path(park_dir) / PARK_RESTORED).is_file()


def unrestored_park(folder=None):
    """The newest park folder whose manifest has no completion marker, or None.

    A park is finished when `restored.json` sits beside its manifest — after a restore, or after a
    park that failed part-way and moved everything back. A crash leaves the manifest alone, so the
    next run finds it here and restores before touching the saves folder."""
    root = park_root(folder)
    if not root.is_dir():
        return None
    runs = [p for p in root.iterdir() if p.is_dir() and _unrestored(p)]
    runs.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    return runs[0] if runs else None


def _new_park_dir(root):
    """A fresh park folder for this run; a second park in the same second gets -2, -3, …"""
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for n in range(1, 100):
        candidate = root / (stamp if n == 1 else f"{stamp}-{n}")
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            continue
    raise OSError(f"could not make a new park folder under {root}")


def _entry(path):
    st = path.stat()
    return {"name": path.name, "size": st.st_size, "mtime": st.st_mtime,
            "mtime_iso": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")}


def _write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=1, default=str))


def _park_no(why, save=None, **extra):
    return {"ok": False, "status": "refused", "why": why, "save": save, **extra}


def _park_keep(save):
    return {norm(save), norm(f"{save}-AUTOSAVE")}


def _pid_alive(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _manifest_owner_alive(manifest):
    if not isinstance(manifest, dict):
        return False
    pid = manifest.get("pid")
    host = manifest.get("host")
    if pid is None or not host:
        return False
    return host == socket.gethostname() and _pid_alive(pid)


def _reversal(park_dir, manifest, reason, moved_back, stuck, **extra):
    """Record a park that failed part-way and moved itself back; returns the refusal line.

    The completion marker (`restored.json`) is written **only when every file came back**. A file
    still parked is a park the next run must finish, so leaving the manifest unrestored is what
    keeps it visible to `_unrestored`, `recover_park` and `restore-saves`: marking it finished hid
    those files for good (audit M-1164 F3)."""
    manifest.update(state="reversed", moved_back=moved_back, stuck=stuck, **extra)
    if stuck:
        reason += (f", but {len(stuck)} stayed parked: {', '.join(stuck)} — run `{RESTORE_CMD}`")
    _write_json(Path(park_dir) / PARK_MANIFEST, manifest)
    if not stuck:
        _write_json(Path(park_dir) / PARK_RESTORED, {
            "restored_at": datetime.datetime.now().isoformat(timespec="seconds"), "reversed": True,
            "reason": reason, "moved_back": moved_back, "stuck": stuck})
    print(f"[pilot] {reason}", flush=True)
    return reason


def park_saves(save, managed=False, folder=None, watch=None, dry_run=False, log=print):
    """Move every entry in the saves folder except `save` and `<save>-AUTOSAVE` into a park folder.

    `folder` is the folder Madden reads (`MADDEN_SAVES_DIR`, default the PC's saves folder); the park
    goes to its sibling `Mu Saves Parked/<timestamp>/`. Each entry is moved by an atomic rename on the
    same filesystem and recorded in the park's `manifest.json` (name, size, mtime, and which save this
    run targets); nothing is ever deleted or overwritten.

    Refusals (one line each, `{"ok": False, "why": …}`): a target `save_name_refusal` refuses (a
    `CAREER-TUNE-*` clone or an allowed managed `CAREER-MU*`, never `CAREER-MUBASE`), a running
    `pipeline.watch_save` (its folder scan would see the parked state), a park an earlier run left
    unrestored (run `restore-saves` instead of parking over it), and a missing target.

    A rename that fails part-way (a file open in Madden, say) moves back everything already moved and
    returns a refusal naming the file; the park is marked finished so it never blocks the next run.
    The count is checked both before and after: only the target and its autosave may be left."""
    why = save_name_refusal(save, managed=managed, verb="booted into")
    if why:
        return _park_no(why, save=save)
    folder = Path(folder) if folder else saves_dir()
    if not folder.is_dir():
        return _park_no(f"no saves folder at {folder}", save=save)
    if (watch or watcher_running)():
        return _park_no("pipeline.watch_save is running: its scan of the saves folder would see the "
                        "parked state, so stop it first", save=save)
    pending = unrestored_park(folder)
    if pending is not None:
        return _park_no(f"an earlier park is unrestored ({pending}): run `{RESTORE_CMD}` instead of "
                        f"parking again", save=save, park_dir=str(pending))
    if not (folder / save).is_file():
        return _park_no(f"no save {save} in {folder}", save=save)
    keep = _park_keep(save)
    entries = sorted(folder.iterdir(), key=lambda p: p.name.upper())
    moving = [p for p in entries if norm(p.name).startswith(CAREER_PREFIX) and norm(p.name) not in keep]
    moving_names = {p.name for p in moving}
    kept = sorted(p.name for p in entries if p.name not in moving_names)
    counts = {"before": len(entries), "after": len(entries)}
    if dry_run:
        return {"ok": True, "dry_run": True, "save": save, "park_dir": None,
                "moved": [p.name for p in moving], "kept": kept, "counts": counts}
    if not moving:
        # The folder already holds only the target: nothing to park, nothing to restore later.
        return {"ok": True, "save": save, "park_dir": None, "moved": [], "kept": kept, "counts": counts}

    park_dir = _new_park_dir(park_root(folder))
    manifest = {
        "parked_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "pid": os.getpid(), "host": socket.gethostname(),
        "state": "moving", "target": save, "target_autosave": f"{save}-AUTOSAVE",
        "saves_dir": str(folder), "park_dir": str(park_dir),
        "entries": [_entry(p) for p in moving], "moved": [], "kept": kept,
        "counts": {"before": counts["before"]},
    }
    _write_json(park_dir / PARK_MANIFEST, manifest)      # before the first rename: a crash is findable
    moved = []
    try:
        for path in moving:
            os.rename(path, park_dir / path.name)        # atomic: same filesystem
            moved.append(path.name)
    except OSError as exc:
        back, stuck = [], []
        for name in reversed(moved):
            try:
                os.rename(park_dir / name, folder / name)
                back.append(name)
            except OSError:
                stuck.append(name)
        manifest.update(failed=path.name, error=str(exc),
                        counts={"before": counts["before"], "after": len(list(folder.iterdir()))})
        reason = _reversal(park_dir, manifest,
                           f"could not move {path.name} out of the saves folder ({exc}); moved "
                           f"{len(back)} file(s) back", back, stuck)
        return _park_no(reason, save=save, park_dir=str(park_dir), moved=moved, moved_back=back, stuck=stuck)

    left = sorted(p.name for p in folder.iterdir())
    strays = [n for n in left if norm(n).startswith(CAREER_PREFIX) and norm(n) not in keep]
    if strays:
        # Something appeared while the moves ran: never leave a half-parked folder. Put back what
        # this park moved, and refuse with the names rather than guess at the newcomer.
        back, stuck = [], []
        for name in reversed(moved):
            try:
                os.rename(park_dir / name, folder / name)
                back.append(name)
            except OSError:
                stuck.append(name)
        reason = (f"the saves folder still holds {', '.join(strays)} after parking; moved "
                  f"{len(back)} file(s) back")
        reason = _reversal(park_dir, manifest, reason, back, stuck, strays=strays, kept=left)
        return _park_no(reason, save=save, park_dir=str(park_dir), moved=moved, moved_back=back,
                        strays=strays, stuck=stuck)

    manifest.update(state="parked", moved=moved, kept=left,
                    counts={"before": counts["before"], "after": len(left)},
                    verified=left == kept)
    _write_json(park_dir / PARK_MANIFEST, manifest)
    log(f"[pilot] parked {len(moved)} save(s) in {park_dir}; {folder} holds {', '.join(left)}")
    return {"ok": True, "save": save, "park_dir": str(park_dir), "manifest": str(park_dir / PARK_MANIFEST),
            "moved": moved, "kept": left, "counts": {"before": counts["before"], "after": len(left)},
            "verified": left == kept}


def restore_saves(park_dir=None, folder=None, watch=None, dry_run=False,
                  force_live_owner=False, log=print):
    """Move every save a park holds back into the saves folder; nothing is deleted or overwritten.

    `park_dir` is a park folder (or its `manifest.json`); without it the newest unrestored park under
    the saves folder's sibling `Mu Saves Parked/` is restored, which is the crash-recovery path. A
    park already marked finished is a no-op. Every destination is checked before the first rename, so
    a conflict refuses the whole restore with the file named instead of half-restoring it.

    Returns `{"ok": True, "restored": [names], "counts": …}` or `{"ok": False, "why": …}`."""
    folder = Path(folder) if folder else saves_dir()
    if park_dir is None:
        park_dir = unrestored_park(folder)
        if park_dir is None:
            return {"ok": True, "park_dir": None, "restored": [], "note": "no unrestored park"}
    park_dir = Path(park_dir)
    if park_dir.is_file() and park_dir.name == PARK_MANIFEST:
        park_dir = park_dir.parent
    manifest_path = park_dir / PARK_MANIFEST
    if not manifest_path.is_file():
        return {"ok": False, "why": f"no {PARK_MANIFEST} in {park_dir}", "park_dir": str(park_dir)}
    if not _unrestored(park_dir):
        return {"ok": True, "park_dir": str(park_dir), "restored": [], "already": True}
    if (watch or watcher_running)():
        return {"ok": False, "park_dir": str(park_dir),
                "why": "pipeline.watch_save is running: its scan of the saves folder would see the "
                       "parked state, so stop it first"}
    manifest = json.loads(manifest_path.read_text())
    if not force_live_owner and _manifest_owner_alive(manifest) and manifest.get("pid") != os.getpid():
        pid = manifest.get("pid")
        host = manifest.get("host")
        return {
            "ok": False,
            "park_dir": str(park_dir),
            "pid": pid,
            "host": host,
            "why": (f"an active run (pid {pid} on {host}) owns {park_dir}; refusing to restore "
                    f"its live park (check `ps -p {pid}` first, or pass --force-live-owner if "
                    f"that PID is stale or reused)"),
        }
    entries = manifest.get("entries") or []
    plan, missing, conflicts = [], [], []
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else str(entry)
        if not name:
            continue
        here, there = park_dir / name, folder / name
        if here.exists():
            (conflicts if there.exists() else plan).append(name)
        elif not there.exists():
            missing.append(name)          # in neither folder: never guess, never silently lose it
    if conflicts:
        return {"ok": False, "park_dir": str(park_dir),
                "why": f"{', '.join(conflicts)} already in {folder} while the park holds a copy: not "
                       f"overwriting it; move that file aside, then run `{RESTORE_CMD}`",
                "conflicts": conflicts}
    if missing:
        return {"ok": False, "park_dir": str(park_dir),
                "why": f"the park records {', '.join(missing)}, but the file is in neither {park_dir} "
                       f"nor {folder}: not guessing; check the folder, then run `{RESTORE_CMD}`",
                "missing": missing}
    if dry_run:
        return {"ok": True, "dry_run": True, "park_dir": str(park_dir), "restored": plan,
                "counts": {"parked": len(plan)}}
    restored = []
    try:
        for name in plan:
            os.rename(park_dir / name, folder / name)
            restored.append(name)
    except OSError as exc:
        failed = name                                     # the file that actually raised
        for back in reversed(restored):                    # keep the state consistent: still parked
            try:
                os.rename(folder / back, park_dir / back)
            except OSError:
                pass
        return {"ok": False, "park_dir": str(park_dir), "restored": [],
                "why": f"could not move {failed} back into {folder} ({exc}); {len(restored)} file(s) "
                       f"re-parked: run `{RESTORE_CMD}`"}
    left = len(list(folder.iterdir()))
    expected = (manifest.get("counts") or {}).get("before")
    done = {"restored_at": datetime.datetime.now().isoformat(timespec="seconds"), "restored": restored,
            "target": manifest.get("target"), "counts": {"before": expected, "after": left},
            "verified": left == expected}
    _write_json(park_dir / PARK_RESTORED, done)
    log(f"[pilot] restored {len(restored)} save(s) from {park_dir} into {folder} "
        f"({left} entr{'y' if left == 1 else 'ies'})")
    return {"ok": True, "park_dir": str(park_dir), "restored": restored,
            "counts": {"before": expected, "after": left}, "verified": left == expected}


def recover_park(folder=None, watch=None, dry_run=False, log=print):
    """Start-up recovery for every job that touches the saves folder (M-1098, JR 2026-11-13).

    A crash can leave the folder parked with the opt-in flag off, so this runs on every saves-folder
    job's start, not on the parking path alone: the newest unrestored park is restored right away
    (one line saying what came back), or — when restoring is unsafe — the job refuses and names the
    exact `restore-saves` command. A clean folder is a single directory listing and prints nothing.

    Returns `(info, why)`: `why` is the refusal line, or None."""
    folder = Path(folder) if folder else saves_dir()
    pending = unrestored_park(folder)
    if pending is None:
        return {}, None
    try:
        manifest = json.loads((Path(pending) / PARK_MANIFEST).read_text())
    except (OSError, ValueError):
        manifest = {}
    owner_alive = _manifest_owner_alive(manifest)
    active = os.environ.get("MU_PILOT_ACTIVE_PARK")
    if active and Path(pending).resolve() == Path(active).resolve() and owner_alive:
        return {}, None
    if owner_alive and manifest.get("pid") != os.getpid():
        return {"park_dir": str(pending), "pid": manifest.get("pid"), "host": manifest.get("host")}, (
            f"an active run (pid {manifest.get('pid')} on {manifest.get('host')}) owns {pending}; "
            f"refusing to restore its live park"
        )
    if dry_run:
        return {"park_dir": str(pending), "dry_run": True, "restored": []}, None
    info = restore_saves(park_dir=pending, folder=folder, watch=watch, log=log)
    if not info.get("ok"):
        return info, (f"an earlier run left {pending} parked and it cannot be restored automatically "
                      f"({info.get('why')}); run `{RESTORE_CMD}` before this job touches the saves "
                      f"folder")
    return info, None


# ------------------------------------------------------------------------------- clone_save
PRUNER = ROOT / "pipeline" / "save_reader" / "prune_capacity.mjs"


def prune_capacity(save, out, timeout=180):
    """Shrink a cloned save's empty table capacity: Highlight 3,200 rows down to 512 frees
    582.8 KB of the 20 MiB unpacked limit the tuning season used to truncate at, and was
    proved in game through the 2026 and 2027 seasons (docs/done/SAVE_CAPACITY_PRUNE_PLAN.md
    §9). Returns (pruned, detail) and never raises: a save that is not an FBCHUNKS file, a
    missing node or a refused rebuild leaves the caller's copy untouched."""
    node = shutil.which("node")
    if node is None:
        return False, "node not on PATH"
    try:
        with open(save, "rb") as fh:
            if fh.read(8) != b"FBCHUNKS":
                return False, "not an FBCHUNKS save"
    except OSError as exc:
        return False, f"unreadable: {exc}"
    report = out.with_suffix(".report.json")
    try:
        proc = subprocess.run(
            [node, str(PRUNER), str(save), "--out", str(out), "--report", str(report)],
            capture_output=True, text=True, timeout=timeout, cwd=str(ROOT),
        )
        if proc.returncode != 0 or not out.is_file():
            lines = (proc.stderr or proc.stdout or "no output").strip().splitlines()
            return False, f"pruner failed: {lines[-1] if lines else 'no output'}"
        data = json.loads(report.read_text()) if report.is_file() else {}
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return False, f"pruner not run: {exc}"
    finally:
        if report.is_file():
            report.unlink()
    saved = data.get("saved", 0)
    return True, f"{len(data.get('tables', []))} tables, {saved} bytes freed"


@job("clone-save")
def clone_save(pilot, src=BASELINE_SAVE, dst=None, folder=None, dry_run=False, progress=None):
    """Copy save `src` to `dst` inside MADDEN_SAVES_DIR. `dst` must be CAREER-TUNE-<name>; an
    existing CAREER-TUNE-* file is replaced, anything else never is. The copy gets a fresh
    mtime, so Madden lists it first. The copy is then capacity-pruned (prune_capacity) so
    every tuning run starts with the headroom the season needs; a refused prune leaves the
    plain copy and reports itself in the result.

    The managed class (P7-00e) is deliberately not clonable: sim_season's `--managed` drives the
    one canonical CAREER-MU* save in place, and a second CAREER-MU* file would keep the real
    LeagueID while also sitting inside the watcher's CAREER-MU* scope."""
    folder = Path(folder) if folder else saves_dir()
    recovered, park_why = recover_park(folder, dry_run=dry_run)
    if park_why:
        return _refuse(park_why, src=src, dst=dst)
    if dst and str(dst).upper().startswith(MANAGED_SAVE_PREFIX):
        return _refuse(f"{dst} is a managed save: it is the canonical franchise, driven in place by "
                       f"sim-season --managed and under the watcher's {MANAGED_SAVE_PREFIX}* scope; "
                       f"clone to {TUNE_SAVE_PREFIX}<name> instead", src=src, dst=dst)
    if not dst or not str(dst).upper().startswith(TUNE_SAVE_PREFIX) or len(dst) <= len(TUNE_SAVE_PREFIX):
        return _refuse(f"destination must be {TUNE_SAVE_PREFIX}<name>, not {dst!r}", src=src, dst=dst)
    if not _valid_save_name(dst) or not _valid_save_name(src):
        return _refuse("save names are plain file names (letters, digits, - and _)", src=src, dst=dst)
    if src.upper() == dst.upper():
        return _refuse("source and destination are the same save", src=src, dst=dst)
    src_path, dst_path = folder / src, folder / dst
    if not src_path.is_file():
        return _refuse(f"no save {src} in {folder}", src=src, dst=dst)
    # a case-insensitive Windows folder: an existing file under any spelling counts
    existing = [p for p in folder.iterdir() if p.name.upper() == dst.upper()]
    for p in existing:
        if not p.name.upper().startswith(TUNE_SAVE_PREFIX):
            return _refuse(f"{p.name} exists and isn't {TUNE_SAVE_PREFIX}*; not overwriting", src=src, dst=dst)
    out = {"status": "ok", "src": str(src_path), "dst": str(dst_path), "overwrote": bool(existing),
           "bytes": src_path.stat().st_size, "park_recovery": recovered}
    if dry_run:
        print(f"[dry-run] would copy {src_path} -> {dst_path}", flush=True)
        return {**out, "copied": False}
    tmp = folder / f".mu-pilot-clone-{os.getpid()}.tmp"      # not CAREER-*: no watcher picks it up
    pruned_tmp = folder / f".mu-pilot-clone-{os.getpid()}.pruned.tmp"
    try:
        shutil.copyfile(src_path, tmp)
        pruned, prune_detail = prune_capacity(tmp, pruned_tmp)
        if not pruned:
            print(f"WARNING: capacity prune skipped ({prune_detail}); {dst} keeps its full table capacity",
                  flush=True)
        os.replace(pruned_tmp if pruned else tmp, dst_path)
    finally:
        for leftover in (tmp, pruned_tmp):
            if leftover.exists():
                leftover.unlink()
    # A fresh clone is the first sha guard record for it (JR 2026-11-19, M-2113 decision 7): the
    # first run against it compares with what this copy actually wrote, not with an empty slot.
    sha = sha256_file(dst_path)
    out = {**out, "copied": True, "pruned": pruned, "prune": prune_detail, "save_sha256": sha}
    if sha:
        try:
            write_save_sha(save_shas_path(getattr(pilot, "run_dir", None)), dst, sha, status="ok",
                           job="clone-save", run_dir=str(getattr(pilot, "run_dir", "")))
        except SaveShasError as e:      # the copy is made; the record is not, and the guard says why
            out["save_sha_error"] = str(e)
            print(f"[pilot] the clone-sha registry was not written: {e}", flush=True)
    return out


# ------------------------------------------------------------------------------- launch
def cmd_exe():
    """The `cmd.exe` to run, resolved for the M-1331 trap (M-1349 F1).

    A bare `cmd.exe` is not on WSL's default PATH on JR's PC, so the launcher died with
    FileNotFoundError before the manager started and every live command needed a manual
    `PATH=/mnt/c/Windows/System32:...` prefix. `shutil.which` finds one on PATH; the Windows
    System32 path is the measured fallback. On a machine without either this is still the bare
    name, so the refusal message says what was tried.
    """
    found = shutil.which("cmd.exe")
    if found:
        return found
    fallback = CMD_EXE_FALLBACK
    return fallback if os.path.exists(fallback) else "cmd.exe"


LAUNCH_TASK_ENV = "MU_LAUNCH_TASK"
SCHTASKS_FALLBACK = "/mnt/c/Windows/System32/schtasks.exe"


def schtasks_exe():
    """`schtasks.exe` on PATH, else the measured Windows path, else the bare name."""
    found = shutil.which("schtasks.exe")
    if found:
        return found
    return SCHTASKS_FALLBACK if os.path.exists(SCHTASKS_FALLBACK) else "schtasks.exe"


def launch_task_pack(task, timeout=30):
    """The `-launch` pack the named scheduled task's own XML runs, or None when it cannot be read.

    JR 2026-11-21: `\\Mu Madden Research Launch` runs `MMCModManager.exe -launch "Mu Tune"` at
    `HighestAvailable`, so `schtasks /run` reaches MMC's elevated symlink step with **no UAC
    prompt** — the prompt that cancelled five applies tonight (M-2430) and every apply since
    23:30. The route is only safe when that pack is the pack asked for, which is audit-h5 F1's
    objection to it, so the task's own XML is read back here rather than assumed."""
    try:
        out = subprocess.run([schtasks_exe(), "/query", "/tn", task, "/xml"], capture_output=True,
                             text=True, timeout=timeout, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    m = re.search(r'-launch\s+"?([^"<\r\n]+)"?', out.stdout or "")
    return m.group(1).strip() if m else None


def task_launch_command(pack):
    """`schtasks /run /tn <task>` for a task whose XML launches exactly `pack`; (None, why) otherwise.

    `MU_LAUNCH_TASK` names the task. With it unset nothing changes. With it set but unreadable or
    holding another pack, this returns a refusal rather than falling back to the direct start: the
    hazard is a launch that reports one pack and plays another (audit-h5 F1)."""
    task = (os.environ.get(LAUNCH_TASK_ENV) or "").strip()
    if not task:
        return None, None
    held = launch_task_pack(task)
    if held is None:
        return None, (f"refused · {LAUNCH_TASK_ENV} names the task '{task}' but its own XML could not be "
                      f"read, so the pack it would launch cannot be proven")
    if held != pack:
        return None, (f"refused · the task '{task}' launches pack '{held}', not '{pack}': `schtasks /run` "
                      f"cannot pass a pack, so it is used only when the task's XML names this one")
    return [schtasks_exe(), "/run", "/tn", task], None


def launch_command(pack):
    """cmd.exe /c start "" "<MMCModManager.exe>" -launch <pack>, through pipeline.game_launch's
    helpers when they import (its own launch() picks a per-game pack from the database, so the
    pilot only borrows the command), else built here the same way.

    The requested `pack` is the only pack this starts: it is the unprivileged `-launch` route,
    used whenever `MU_LAUNCH_TASK` names no task. That opt-in is **supported**, not retired — the
    elevated scheduled-task route lives in `task_launch_command` (above) and is used only when the
    task's own XML is read back and proved to launch this same pack (audit-h5 F1). `launch`
    records which of the two ran as `launch_start` (`task:<name>` or `cmd-start`)."""
    try:
        from pipeline import game_launch
    except Exception:
        exe = os.environ.get("MMC_MOD_MANAGER_EXE") or os.path.join(
            os.environ.get("MMC_MANAGER_DIR", DEFAULT_MANAGER_DIR), MANAGER_EXE)
        m = re.match(r"^/mnt/([a-zA-Z])(/.*)?$", exe)
        if m:
            exe = f"{m.group(1).upper()}:" + (m.group(2) or "/").replace("/", "\\")
        return [cmd_exe(), "/c", "start", "", exe, "-launch", pack]
    return game_launch.command(game_launch.manager_exe(), pack)


def manager_dir():
    """The Mod Manager's own folder in WSL form: MMC_MOD_MANAGER_EXE's directory when set (a Windows
    form is converted), else MMC_MANAGER_DIR, else the default."""
    exe = os.environ.get("MMC_MOD_MANAGER_EXE")
    if exe:
        m = re.match(r"^([a-zA-Z]):[\\/](.*)$", exe)
        if m:
            converted = "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/")
            return os.path.dirname(converted) or DEFAULT_MANAGER_DIR
        return os.path.dirname(exe) or DEFAULT_MANAGER_DIR
    return os.environ.get("MMC_MANAGER_DIR", DEFAULT_MANAGER_DIR)


def launch_cwd():
    """Where cmd.exe must run for `-launch` to work: the Mod Manager's own folder.

    Frosty resolves the pack against its own directory. Started from anywhere else — this job used
    `cwd="/mnt/c"` — the executor throws "errors occurred while attempting to load the following
    mod: <name>" and no Madden window ever appears, which read as a broken mod and as a launch
    timeout for three attempts on 2026-11-12 before the working directory was found to be the
    difference (docs/reference/MUSE_EMBER_EVALUATION.md §2.2)."""
    return manager_dir()


def _manager_running():
    """True when MMCModManager.exe is open. A machine without tasklist (Linux tests, CI) reads False."""
    try:
        from pipeline.mod_packs import manager_running
        return bool(manager_running())
    except (SystemExit, Exception):        # noqa: B014 - SystemExit is what mod_packs raises unwrapped
        return False


def _madden_running():
    from pipeline.gpu_queue import process_check
    return process_check.is_madden_running()


def _wsl_form(path):
    """A Windows path (`C:\\Games\\…`) in WSL form (`/mnt/c/Games/…`); anything else unchanged."""
    m = re.match(r"^([a-zA-Z]):[\\/](.*)$", str(path))
    if m:
        return "/mnt/" + m.group(1).lower() + "/" + m.group(2).replace("\\", "/")
    return str(path)


def moddata_dir():
    """The ModData root the Mod Manager fills (`<game>\\ModData`), in WSL form.

    `MU_MODDATA_DIR` overrides it (a test, or a game installed elsewhere); otherwise it is the
    measured path the 2026-11-17 Tier T run's `ModData\\Mu Test` sat under."""
    override = os.environ.get(MODDATA_DIR_ENV)
    if override:
        return Path(_wsl_form(override))
    return Path("/mnt/c", *MODDATA_SUBPATH)


def _scan_work(root, limit=STALL_SCAN_MAX):
    """(file count, newest mtime in ns) of everything under `root`, or None when unreadable.

    Bounded (`limit` entries) and read-only: it is sampled once per window poll, so a 4.3 GB pack's
    tree is never walked whole again and again. A directory's own mtime counts too, because creating
    a file moves it before the file itself is finished. An existing but empty folder is `(0, 0)`,
    not None: the Tier T manager had created `ModData\\Mu Test` and then stopped writing into it,
    which is exactly the stall to catch."""
    count, newest, readable = 0, 0, False
    stack = [str(root)]
    while stack and count < limit:
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                readable = True
                for entry in entries:
                    try:
                        newest = max(newest, entry.stat(follow_symlinks=False).st_mtime_ns)
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            count += 1
                    except OSError:
                        continue
                    if count >= limit:
                        break
        except OSError:
            continue
    return (count, newest) if readable else None


def _scan_manager_files(directory, limit=64):
    """(count, newest mtime in ns) of the manager's own launch script and logs, or None."""
    count, newest, readable = 0, 0, False
    try:
        with os.scandir(directory) as entries:
            readable = True
            for entry in entries:
                name = entry.name.lower()
                if not (name in MANAGER_OWN_FILES or name.startswith("crashlog") or name.endswith(".log")):
                    continue
                try:
                    newest = max(newest, entry.stat(follow_symlinks=False).st_mtime_ns)
                except OSError:
                    continue
                count += 1
                if count >= limit:
                    break
    except OSError:
        return None
    return (count, newest) if readable else None


def manager_progress(pack=None, directory=None, moddata=None):
    """A fingerprint of what a live Mod Manager is writing for `pack`, or None when nothing is readable.

    Two read-only sources: the pack's own `ModData/<pack>` tree (the executor fills it with the links
    it makes) and the manager's own `run.bat`/`*.log`/`crashlog*` files in its folder. A pack switch
    (a ~4.3 GB copy) advances the count and the newest mtime continuously; a manager waiting on a
    dialog does not (Tier T, M-1838). None means the wait has nothing to watch, so it keeps the whole
    `--launch-timeout` — the cap never fires on a machine where neither path can be read."""
    root = Path(moddata) if moddata is not None else moddata_dir()
    if pack:
        root = root / str(pack)
    written = _scan_work(root)
    own = _scan_manager_files(Path(directory) if directory is not None else Path(manager_dir()))
    sources = [s for s in (written, own) if s is not None]
    if not sources:
        return None
    return (sum(s[0] for s in sources), max(s[1] for s in sources))


def _idle(pilot, poll):
    """Wait `poll` seconds: the pilot's change-driven `idle`, else a plain `sleep` (plan §2.4).

    A job test's stand-in pilot need not carry the whole `Pilot` interface; the fallback is exactly
    the fixed sleep these waits used before."""
    idle = getattr(pilot, "idle", None)
    if callable(idle):
        idle(poll)
    else:
        pilot.sleep(poll)


@contextlib.contextmanager
def _recovering(pilot):
    """`pilot.recovering()` when the pilot has one: the frozen-unknown one-Back window (plan §2.5)."""
    recovering = getattr(pilot, "recovering", None)
    if not callable(recovering):
        yield
        return
    with recovering():
        yield


def _take_back(pilot, poll):
    """Press the one Back a frozen UNKNOWN asked for, when this pilot can ask for one."""
    take = getattr(pilot, "take_back", None)
    return bool(callable(take) and take(wait=poll))


def _back_recover(pilot, screen, why=""):
    """One Back on a screen that will not clear, when the pilot's own rule allows it.

    The rule — which screens may take one, one per screen, the run's budget, and the confirm block —
    lives on `Pilot._back_recovery_allowed` (JR 2026-11-30, M-3112/M-3115/M-3116). A stand-in pilot
    in a job test without it never takes a Back, so the wait still hands back exactly as before.
    """
    recover = getattr(pilot, "back_recover", None)
    return bool(callable(recover) and recover(screen, why))


@contextlib.contextmanager
def _defer_unknown_wait(pilot, enabled=True):
    """`pilot.defer_unknown_wait()` when the pilot has one and this wait times the frame itself."""
    defer = getattr(pilot, "defer_unknown_wait", None)
    if not (enabled and callable(defer)):
        yield
        return
    with defer():
        yield


def wait_known(pilot, screens, timeout, poll=2.0, what=None):
    """Look until one of `screens` shows. UNKNOWN frames (loading, intros, sim progress) are
    waited out; at `timeout` the stop is Unknown when the screen is still unrecognised, else
    Stuck. Forbidden screens stop on sight (Pilot.look).

    The wait idles on the picture (`pilot.idle`, plan §2.4) rather than sleeping a fixed `poll`, and
    runs inside `pilot.recovering()` so a frozen UNKNOWN whose last known screen says
    `unknown_back` gets its one Back — through `pilot.take_back`, i.e. the ordinary `press`.

    **A screen that will not clear gets one Back before the hand-back** (JR 2026-11-30, M-3112/M-3116):
    at `timeout` the pilot's own rule (`_back_recovery_allowed`) decides whether this screen may take
    one — `ADVANCE_MENU`'s stuck FORCE ADVANCE flyout, or a known-unknown opted in with
    `back_on_timeout` — and, when it may, the Back is pressed and the wait looks again. A screen in
    `screens` is then returned as the wait's own answer (in `_sim_one_week` that is the hub the
    recovery landed on, and the week is read there before anything else); anything else stops naming
    both the stalled screen and where the Back reached.
    """
    end = pilot.clock() + timeout
    what = what or str(list(screens))
    with patience(pilot, timeout + 10 * poll, poll), _recovering(pilot):
        while True:
            frame, screen = pilot.look()
            if _take_back(pilot, poll):
                continue
            if screen in screens:
                return frame, screen
            if pilot.clock() >= end:
                stalled = screen
                if _back_recover(pilot, stalled, f"waited {timeout}s for {what}"):
                    frame, screen = pilot.look()
                    if screen in screens:
                        return frame, screen
                    what = f"{what} (one Back from {stalled} reached {screen})"
                if screen in IN_PLAY_SCREENS:
                    pilot.stop(f"screen still unrecognised after {timeout}s waiting for {what}", Unknown)
                pilot.stop(f"waited {timeout}s for {what}, still on {screen}", Stuck)
            _idle(pilot, poll)


def wait_menu(pilot, timeout, poll=2.0, stall=LOAD_STALL, cold_start=False):
    """Look until a menu is up, pressing through the catalogued boot on the way.

    A cold boot is not a passive wait: the MMC ACCOUNT ERROR, the EA/MADDEN splash and the
    title each need one Space (pressed through confirm_on, the catalogued labels), and until
    then nothing changes (live 2026-11-11 on Mu Test: BOOT_SPLASH sat for the whole 300 s and
    a launch job stopped Unknown). The menus are MENU_SCREENS: the vanilla mode menu, the
    Franchise panel a one-mode menu opens on (Mu Franchise Only), a warm start straight on
    CURRENT FRANCHISES, or a loaded hub.

    A cold boot can also land in the EA TRAX music menu (halftime-capture-2, 2026-11-13), which
    used to read as TITLE_SCREEN and loop. Its measured exit is Back, then a frame with no
    readable UI, then one Space onto the MMC ACCOUNT_ERROR (the title's own PRESS ANY BUTTON,
    unreadable there) — so `EA_MUSIC` gets Back once, and at most `BOOT_BLIND_PRESSES` blind
    Spaces are allowed on the frame that follows it, never twice in a row.

    **A load that will never finish hands back early** (M-1865 Scope C; MADDEN_PILOT.md §5.7):
    `stall` (`--load-stall`, default `LOAD_STALL` 120 s) is how long the frame the wait is looking
    at may stay *identical* — screen name, known-unknown signature and OCR lines — before the wait
    stops. Run 014233 sat on one MADDEN/EA load frame for 21 looks (73 s) with a 600 s launch
    budget still to burn, and the same budget was spent on nothing. A changed screen, signature or
    word resets the clock, so a load that is still moving keeps the whole budget, and a load that
    is not moving costs `stall` seconds instead of the launch budget. The stop is a hand-back in
    `boot-game` (it carries `load_stall`), and `launch` reports the same reason as a stop; nothing
    is pressed after it. The frame *hash* is deliberately not part of the sample: an animation
    moves the pixels while the load goes nowhere, and it would reset the clock forever.
    """
    end = pilot.clock() + timeout
    blind = 0
    was_music = False
    last_sample, stalled_since = None, None
    with patience(pilot, timeout + 10 * poll, poll), _recovering(pilot), \
            _defer_unknown_wait(pilot, stall):
        while True:
            frame, screen = pilot.look()
            if _take_back(pilot, poll):
                continue
            if screen in MENU_SCREENS:
                return frame, screen
            now = pilot.clock()
            if now >= end:
                if screen == UNKNOWN:
                    pilot.stop(f"screen still unrecognised after {timeout}s waiting for a menu", Unknown)
                pilot.stop(f"waited {timeout}s for a menu, still on {screen}", Stuck)
            if stall:
                sample = _frame_sample(pilot)
                if sample != last_sample:
                    last_sample, stalled_since = sample, now
                elif stalled_since is not None and now - stalled_since >= stall:
                    _load_stall_stop(pilot, now - stalled_since, sample)
            if screen in BOOT_SCREENS:
                # A cold boot this job started itself has no franchise loaded, so a logo-only
                # boot frame that shows none of the screen's `confirm_needs` words is still the
                # boot: one bounded blind Space gets it moving. MEASURED 2026-12-14 (fatigue
                # probe block 1): after the 2026-12-08 update the splash draws the MADDEN 27 logo
                # with no PRESS ANY BUTTON / FROSTBITE / ELECTRONIC ARTS line, classifies
                # TITLE_SCREEN on the MADDEN word, and `confirm_on` refused it forever, so the
                # cold boot stalled. The guard it protects (a saved frame from a loaded franchise
                # that only looks like the title, audit-11 LV2 F1) still applies whenever the
                # game was already running: `cold_start` is passed only by a launch that started
                # the process itself.
                needs = pilot.spec(screen).get("confirm_needs") or []
                if cold_start and needs and not any(frame.has(w) for w in needs) \
                        and blind < BOOT_BLIND_PRESSES:
                    pilot.press("select", _confirm=True, wait=2.0)
                    blind += 1
                    continue
                pilot.confirm_on(screen, "PRESS ANY BUTTON", wait=2.0)
                was_music = False
                continue
            if screen == "EA_MUSIC":
                pilot.press("back", wait=2.0)     # the measured way out of the music menu
                was_music = True
                blind = 0
                continue
            if screen == "ACCOUNT_ERROR":
                pilot.dismiss("ACCOUNT_ERROR")     # OK is the focused default; the catalog exits on it
                was_music = False
                continue
            if was_music and screen == UNKNOWN and blind < BOOT_BLIND_PRESSES:
                # The frame between the music menu and the account notice carries no readable UI;
                # the title's key is still Space. Bounded, and only right after EA_MUSIC.
                pilot.press("select", _confirm=True, wait=2.0)
                blind += 1
                continue
            _idle(pilot, poll)


def _frame_sample(pilot):
    """One load-progress sample: the screen, its known-unknown signature and its OCR words.

    The twin of `_stall_sample`'s file/mtime/window-title fingerprint on the discovery side: what
    the pilot can actually read off the frame it is waiting on. Two looks with the same screen,
    the same signature and the same normalised lines are the same picture going nowhere; a changed
    one is progress (`wait_menu` resets its clock on it). The frame hash is not used on purpose —
    an animation moves the pixels while the load goes nowhere, and it would reset the clock
    forever."""
    screen = pilot.screen
    signature = ""
    if screen == UNKNOWN:
        try:
            signature = (unknown_signature(pilot.frame, pilot.catalog) or (None, None))[0] or ""
        except Exception:                     # noqa: BLE001 - a sample never hides the wait
            signature = ""
    lines = tuple(getattr(pilot.frame, "_norm_lines", ()) or ())
    return (screen, signature, lines)


def _load_stall_stop(pilot, stalled, sample):
    """Stop a launch whose pre-menu frame has not changed for `--load-stall` seconds.

    M-1865 Scope C: the load art is not a screen (no key may be pressed on it), so the menu wait
    could only sit there until the launch budget ran out. Naming the screen and the frame's own
    signature turns that into a hand-back in `boot-game` (exit 2) with `load_stall` on the stop —
    the screen, the seconds and what was watched — well before `--launch-timeout` is gone. Nothing
    was pressed after it, and the run dir keeps the frames either way."""
    screen, signature, lines = sample
    what = signature or ("an unreadable frame" if not lines else "".join(f" {ln}" for ln in lines[:2]).strip())
    next_text = ("the game is stuck on its load: close it (and EA Desktop if it shows no window) and "
                 "launch again; the pilot pressed nothing more")
    reason = (f"the pre-menu frame has not changed for {int(round(stalled))}s "
              f"({screen}{f' [{signature}]' if signature else ''}): the load is not progressing, so "
              f"the launch was given up early instead of spending the rest of --launch-timeout")
    if what and not signature:
        reason += f" (it reads {what[:120]!r})"
    try:
        pilot.stop(reason, Stuck)
    except PilotStop as error:
        error.info["load_stall"] = {
            "seconds": int(round(stalled)), "screen": screen, "signature": signature or None,
            "lines": list(lines[:6]), "next": next_text,
        }
        raise


def splash_watch_names():
    """The image names one splash read asks about: the game, the splash holders, the ones left, and
    the Mod Manager (a running manager means another launch is in flight, so the clear skips)."""
    return (SPLASH_GAME, MANAGER_EXE, *SPLASH_HOLDERS, *SPLASH_LEFT)


def splash_read(names=None, caller=None):
    """``{name: {"alive", "pids", "age_s", "youngest_age_s"}}`` for one splash read, or None.

    The read goes through the run's own driver when one is given (`caller`, normally the pilot's
    `driver.call`), so a `--dry-run`'s scripted driver answers it and no real `tasklist` is run
    (audit-10 F1). The driver's `processes` verb is the one read (win_agent: `tasklist` for the
    PIDs plus each process's start time), so the same call that proves a helper is alive also
    proves how old it is — the age is what tells a queued launch from one already in flight.

    `age_s` is the **oldest** PID's age (the set's age), and `youngest_age_s` its newest: a set can
    hold a launch in flight beside a stale sibling, and the clear needs both to tell them apart
    (audit-10 N2). A driver that answers only `age_s` leaves `youngest_age_s` equal to it.

    Without a caller — or on a driver that does not know the verb — it falls back to the read-only
    `tasklist` probe (`process_running`); under pytest, and on a machine with no `tasklist.exe`,
    that answers None, and the splash code then records that it could not tell rather than acting
    on a guess."""
    names = list(names or splash_watch_names())
    if caller is not None:
        try:
            out = caller(["processes", "--names", ",".join(names)])
        except Exception:                    # noqa: BLE001 - unreadable is not a refusal
            return None
        table = out.get("processes") if isinstance(out, dict) and out.get("ok") else None
        if not isinstance(table, dict):
            return None
        read = {}
        for name in names:
            info = table.get(name) if isinstance(table.get(name), dict) else {}
            pids = info.get("pids") if isinstance(info.get("pids"), list) else []
            age = info.get("age_s") if isinstance(info.get("age_s"), (int, float)) else None
            youngest = info.get("youngest_age_s")
            read[name] = {"alive": bool(info.get("alive")),
                          "pids": [int(pid) for pid in pids],
                          "age_s": age,
                          "youngest_age_s": (youngest if isinstance(youngest, (int, float))
                                             else age)}
        return read
    table = process_running(names)
    if table is None:
        return None
    return {name: {"alive": bool(alive), "pids": [], "age_s": None, "youngest_age_s": None}
            for name, alive in table.items()}


def splash_processes(names=None, caller=None):
    """``{name: bool}`` for one splash read, or None when this machine cannot answer."""
    table = splash_read(names, caller=caller)
    return None if table is None else {name: bool(info.get("alive")) for name, info in table.items()}


def _splash_pids(result):
    """``(killed, stale)`` PIDs out of a kill result: ``{"killed", "stale"}`` or a bare list.

    A list is what an injected kill (a test, or an older caller) returns; the driver returns the
    pair, where `stale` holds PIDs that had already exited between its own process read and
    `taskkill` (EA's short-lived `compatibility32\\EADesktop.exe` child shares the image name).
    Those are recorded, not raised: a process that is already gone was ended as asked."""
    def _pids(value):
        return [int(pid) for pid in value] if isinstance(value, list) else []

    if isinstance(result, list):
        return _pids(result), []
    if not isinstance(result, dict):
        return [], []
    return _pids(result.get("killed")), _pids(result.get("stale"))


def kill_splash_holder(name, caller=None):
    """End every reachable instance of one splash holder through the driver's own `kill` verb.

    Returns ``{"killed": [...], "stale": [...]}`` through the run's driver (`caller`) or `win.call`
    when none is given, so a dry run's scripted driver is the one that answers (audit-10 F1).
    Whatever it raises is the caller's to record: the driver refuses a process it may not end — an
    elevated helper — with its own message, and a launch that is already up must not fail over the
    splash. A kill that ended some PIDs and then met one that had already exited is **not** that:
    the PIDs that died ride on the error and the receipt keeps them (audit-10 F7)."""
    result = (caller or win.call)(["kill", "--name", name])
    killed, stale = _splash_pids(result)
    return {"killed": killed, "stale": stale}


def _splash_error(error):
    """One failed kill in the receipt's own words, with a refused (denied) kill named as such.

    A partly successful kill carries the PIDs it already ended (and any stale ones) on the driver's
    own result; they are copied onto the entry so the receipt never loses a process that died
    (audit-10 F7)."""
    text = str(error) or type(error).__name__
    denied = any(marker in text.casefold() for marker in SPLASH_DENIED_MARKERS)
    out = {"error": text, "error_type": type(error).__name__, "access_denied": denied}
    carried = getattr(error, "result", None)
    if not isinstance(carried, dict):
        carried = getattr(error, "extra", None)
    if isinstance(carried, dict):
        for key in ("killed", "stale"):
            value = carried.get(key)
            if isinstance(value, list) and value:
                out[key] = [int(pid) for pid in value]
    return out


PERMISSIONS_DIALOG_RE = re.compile(r"dialogId=\[(\d+)\].*requires permissions", re.I)
PERMISSIONS_ANSWER_RE = re.compile(r"dialogId=\[(\d+)\].*buttonIndex=\[(\d+)\]", re.I)
PERMISSIONS_SCAN_LINES = 2000      # how much of EA's own log the dialog check reads
EA_DIALOG_LOG = "EADesktop.log"    # the client's own log: it writes the dialog *and* its answer
EA_DIALOG_BACKUP = "EADesktop.bak" # read only when the live log is absent (EA rotates at about 16 MB)
EA_DIALOG_MAX_AGE_S = 600          # a dialog older than this is not evidence that a launch is queued now
_DIALOG_TIME_RE = re.compile(r"\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)Z\]")
_DIALOG_PID_RE = re.compile(r"\bPID:\s*(\d+)")


def _log_line_time(line):
    """The UTC epoch of one EA log line's own `[ISO]` timestamp, or None when it carries none."""
    found = _DIALOG_TIME_RE.search(line)
    if not found:
        return None
    try:
        return datetime.datetime.fromisoformat(found.group(1)).replace(
            tzinfo=datetime.timezone.utc).timestamp()
    except ValueError:
        return None


def ea_permissions_dialog(directory=None, not_before=None, pids=None):
    """EA's last `This game requires permissions` dialog and whether it was answered.

    M-2230's measured cause of a launch that never completed: `EADesktop` raised the dialog, the
    helper held the launch behind it, and the dialog was never answered. Only **`EADesktop.log`**
    records both halves — the dialog and its `buttonIndex` answer. EA's launch helper logs every
    dialog it shows and never the answer, so reading the helper's log (or whichever file had the
    newest mtime) reported even an answered dialog as unanswered (audit-10 N1);
    `EADesktop.bak` is read only when the live log is absent.

    **The evidence is bounded in time, and the bound is on the result** (audit-10 N1):
    `not_before` (epoch seconds) drops a dialog raised before it, and `pids` (the live
    `EADesktop.exe` PIDs) drops one raised by another client instance. A dialog with no timestamp
    cannot be bounded, so it is not evidence. `clear_splash_before_start` passes both, with the
    bound never earlier than the oldest live helper's start and never older than
    `EA_DIALOG_MAX_AGE_S`, so this morning's dialog cannot justify a kill tonight.

    Returns ``{"dialog_id", "unanswered", "file", "at", "time", "pid"}`` or None: `at` is the
    dialog's own timestamp and `time` its epoch, carried so a later reader can audit the decision.
    Read-only, and a missing or unreadable log is no answer at all."""
    root = Path(directory) if directory is not None else ea_log_dir()
    if root is None or not root.is_dir():
        return None
    path = root / EA_DIALOG_LOG
    if not path.is_file():
        path = root / EA_DIALOG_BACKUP
        if not path.is_file():
            return None
    try:
        lines = path.read_text(errors="replace").splitlines()[-PERMISSIONS_SCAN_LINES:]
    except OSError:
        return None
    wanted = None if pids is None else {int(pid) for pid in pids}
    accepted = None if not_before is None else float(not_before)
    last, when, raised_by, answered = None, None, None, False
    for line in lines:
        shown = PERMISSIONS_DIALOG_RE.search(line)
        if shown:
            at = _log_line_time(line)
            if at is None:                    # unbounded evidence is not evidence (N1)
                continue
            if accepted is not None and at < accepted:
                continue
            pid = _DIALOG_PID_RE.search(line)
            pid = int(pid.group(1)) if pid else None
            if wanted and pid is not None and pid not in wanted:
                continue                      # another EADesktop instance raised it
            last, when, raised_by, answered = shown.group(1), at, pid, False
            continue
        reply = PERMISSIONS_ANSWER_RE.search(line)
        if reply and last is not None and reply.group(1) == last:
            answered = True
    if last is None:
        return None
    return {"dialog_id": last, "unanswered": not answered, "file": str(path),
            "at": datetime.datetime.fromtimestamp(when, datetime.timezone.utc).isoformat(
                timespec="milliseconds"),
            "time": when, "pid": raised_by}


def clear_splash_before_start(keep_splash=False, caller=None, dry_run=False):
    """Clear a queued or stuck EA launch **before** the start, and say what was there (JR 2026-11-19).

    A helper left by an earlier launch waits its own 60 s watchdog for a launch-complete event that
    never comes and then holds the shared-RTP splash; the next launch's hand-off lands behind it, so
    the game never appears. On 2026-11-19 the same queue came from an unanswered EA `This game
    requires permissions` dialog inside `EADesktop` itself, and the fix that worked was to kill
    **every** EA process and relaunch (`MADDEN_FAILURES.md` §7, M-2230). So this does the same, but
    only when there is something to clear, and only when it really is a queued launch:

    * a **launch already in flight** looks identical (the helper is up, `Madden27.exe` has not
      spawned yet, about 26 s on M-2230's receipts), so the clear asks the helper's **age**: under
      its own `EA_HELPER_WATCHDOG_S` (60 s) it is working and is left alone, and a young helper is
      **never** overridden by a dialog — a launch behind a real dialog is old within 60 s and the
      next launch clears it by age (audit-10 N1);
    * a set holding **any** PID younger than that watchdog is in flight and is left alone too: the
      set's age is its oldest member, so a 5 s helper beside a 600 s `EALauncher` reads 600 s old
      and is still not a stale launch (audit-10 N2);
    * EA's **unanswered permissions dialog** is M-2230's other measured queued state, and it counts
      only when it is recent evidence: it must come from `EADesktop.log` (never the helper's log),
      from the live `EADesktop.exe`, raised after the oldest live helper started and no more than
      `EA_DIALOG_MAX_AGE_S` ago (audit-10 N1). A dialog from hours ago justifies nothing;
    * `MMCModManager.exe` running is another launch in flight and is left alone too (the manager-open
      refusal already stops this run before the clear);
    * a machine that can read neither the age nor a recent dialog does not guess: it records that and
      clears nothing.

    With no stale helper there is nothing queued, and the app is **left alone**: it is what receives
    MMC's launch. A game that is already running is left entirely alone too — its helper belongs to
    that launch — and `--keep-splash` suppresses the clear while still recording what was there.
    `dry_run` (`--dry-run`) reads and kills nothing at all (audit-10 F1), and the read and the kills
    go through `caller`, the run's own driver, so the scripted driver answers a dry run.

    **It runs after the refusal checks** (audit-10 F3): `launch`/`boot-game` call it from
    `_start_madden`, after the preflight, boot-game's save and sha guards and the manager-open check,
    so a run that refuses anyway kills nothing. A helper this run could not end (an elevated one) is
    named on `uncleared` and `_start_madden` refuses before the start, which is the one case where
    the operator must act. `result["splash"]["prelaunch"]` carries the block, with the ages and the
    dialog evidence it decided on (`helper_age_s`, `youngest_age_s`, `dialog`, `dialog_not_before`)
    so the decision is auditable."""
    receipt = {"at": datetime.datetime.now().isoformat(timespec="seconds"),
               "kept": bool(keep_splash), "skipped": None, "found": [], "killed": [], "errors": [],
               "stale": [], "readable": None, "queued": None, "helper_age_s": None,
               "youngest_age_s": None, "dialog": None, "dialog_not_before": None,
               "uncleared": []}
    if dry_run:
        receipt["skipped"] = "dry run"
        return receipt
    table = splash_read(caller=caller)
    receipt["readable"] = table is not None
    if table is None:
        return receipt                      # a machine that cannot answer is not a guess
    alive = {name: info.get("alive") for name, info in table.items()}

    def up(name):
        return bool(alive.get(name))

    if up(SPLASH_GAME):
        receipt["skipped"] = f"{SPLASH_GAME} is already running: its helper belongs to that launch"
        return receipt
    receipt["found"] = [name for name in (*SPLASH_HOLDERS, *SPLASH_LEFT) if up(name)]
    if keep_splash:
        return receipt
    if up(MANAGER_EXE):
        receipt["skipped"] = (f"{MANAGER_EXE} is running: a launch is already in flight, so "
                              f"nothing is cleared")
        return receipt
    helpers = [name for name in SPLASH_CLEAR_BEFORE if up(name)]
    if not helpers:
        receipt["skipped"] = (f"no stale splash holder: EADesktop.exe is left to receive MMC's "
                              f"launch")
        return receipt
    ages = [table[name].get("age_s") for name in helpers if table[name].get("age_s") is not None]
    young = [table[name].get("youngest_age_s") for name in helpers
             if table[name].get("youngest_age_s") is not None]
    age = max(ages) if ages else None                   # the set's age is its oldest member (N2)
    if age is not None:
        young.append(age)                               # a read with one age reports the oldest
    youngest = min(young) if young else None             # ... and its newest decides "in flight"
    now = time.time()
    bound = now - EA_DIALOG_MAX_AGE_S                   # recent evidence only (N1)
    if age is not None:
        bound = max(bound, now - age)                   # ... and never before the helper started
    dialog = ea_permissions_dialog(not_before=bound,
                                   pids=table.get(EA_PROCESS, {}).get("pids") or None)
    receipt["helper_age_s"] = age
    receipt["youngest_age_s"] = youngest
    receipt["dialog"] = dialog
    receipt["dialog_not_before"] = datetime.datetime.fromtimestamp(
        bound, datetime.timezone.utc).isoformat(timespec="milliseconds")
    queued_dialog = bool(dialog and dialog.get("unanswered"))
    if youngest is not None and youngest < EA_HELPER_WATCHDOG_S:
        receipt["skipped"] = (f"a launch helper {youngest:.0f}s old is a launch in flight (its "
                              f"watchdog is {EA_HELPER_WATCHDOG_S}s): nothing is cleared")
        return receipt
    unread = [name for name in helpers
              if table[name].get("pids") and table[name].get("age_s") is None]
    if (age is None or unread) and not queued_dialog:
        receipt["skipped"] = ("the helper's age could not be read and EA's log holds no recent "
                              "unanswered permissions dialog: not clearing a launch that may be "
                              "in flight")
        return receipt
    receipt["queued"] = True
    for name in SPLASH_HOLDERS:
        if not up(name):
            continue
        try:
            killed, stale = _splash_pids(kill_splash_holder(name, caller=caller))
        except Exception as error:           # noqa: BLE001 - a stale helper never fails a start
            entry = {"name": name, **_splash_error(error)}
            receipt["errors"].append(entry)
            if name in SPLASH_CLEAR_BEFORE:
                receipt["uncleared"].append(name)
            continue
        if killed:
            entry = {"name": name, "pids": killed}
            if stale:
                entry["stale"] = stale
            receipt["killed"].append(entry)
        if stale and not killed:
            receipt["stale"].append({"name": name, "pids": stale})
    return receipt


class _SplashWatch:
    """Kill the EA splash holders the moment the game's own process exists (JR 2026-11-19).

    The splash is `EALaunchHelper.exe`'s shared RTP window: it opens on **every** launch and is only
    dismissed by a kill (`MADDEN_FAILURES.md`; measured 2026-11-18 offline, M-1917, and 2026-11-19
    holding a launch queued behind an unanswered EA permissions dialog, M-2230). The dismissal waits
    for `Madden27.exe` — by exe name, never by window title, because the splash's own window is titled
    `EA Splash Screen` and the game's window is the one being covered — and then kills
    `SPLASH_HOLDERS` (both helpers and `EADesktop.exe`), all instances, in one pass.
    `EABackgroundService.exe` and `EACefSubProcess.exe` are never killed, and the receipt says so.

    **It invents no second wait.** `_wait_window` already polls the machine until the game's window
    appears; this rides that poll, so the read that notices the game is the read that kills it. The
    wait's own budget is the bound, and a launch whose game never appears kills nothing.

    **It never fails a launch.** A machine that cannot read the process list, a helper that is not
    there and a kill the driver refuses are all recorded on `receipt` and the run continues; the
    game is already up, so the splash is a nuisance, not the run's outcome. The receipt carries
    what was alive when the game appeared, what was killed (with PIDs), what was deliberately left,
    any refusal with `access_denied` set, and the timestamps.

    `keep=True` (`--keep-splash`) suppresses the kill entirely, for a run that wants the splash left
    in place as evidence; the receipt still records what was there.

    **Every read and kill goes through the run's driver** (audit-10 F1): `caller` is the pilot's
    `driver.call`, so a `--dry-run`'s scripted driver answers both and nothing real is read or
    ended. `dry_run` is belt and braces: it short-circuits the whole poll and records
    `skipped: "dry run"`. A kill that ends some PIDs and then meets one that had already exited
    records both (audit-10 F7), and `killed` holds only names that were alive and returned at
    least one PID (audit-c1's LOW): a name that was never there is not a kill."""

    def __init__(self, keep=False, processes=None, kill=None, caller=None, dry_run=False):
        self.keep = bool(keep)
        self.dry_run = bool(dry_run)
        self._processes = processes or (lambda: splash_processes(caller=caller))
        self._kill = kill or (lambda name: kill_splash_holder(name, caller=caller))
        self._done = False
        self.receipt = {
            "prelaunch": None,                 # filled by `clear_splash_before_start` at the start
            "dismissed": False, "kept": self.keep, "game": SPLASH_GAME,
            "game_seen_at": None, "dismissed_at": None, "found": [], "killed": [],
            "left": dict(SPLASH_LEFT), "errors": [], "readable": None, "skipped": None,
            "stale": [],
        }

    def poll(self, game_window=False):
        """One read of the machine. Kills the splash holders the first time the game exists.

        `game_window` is the window wait's own evidence that `Madden27.exe` owns a window on screen:
        it stands in for a process table that cannot be read. Nothing happens before the game is
        seen, and nothing happens twice. A dry run neither reads nor kills."""
        if self._done:
            return
        if self.dry_run:
            self.receipt["skipped"] = "dry run"
            return
        try:
            table = self._processes()
        except Exception:                    # noqa: BLE001 - a failed read never ends a launch (F6)
            table = None
        self.receipt["readable"] = table is not None
        readable = table is not None
        table = table or {}
        alive = [name for name in (*SPLASH_HOLDERS, *SPLASH_LEFT) if table.get(name)]
        if not (table.get(SPLASH_GAME) or game_window):
            return
        self._done = True
        now = datetime.datetime.now().isoformat(timespec="seconds")
        self.receipt["game_seen_at"] = now
        self.receipt["found"] = alive
        if self.keep:
            return                                   # `--keep-splash`: evidence first, no kill
        self.receipt["dismissed"] = True
        self.receipt["dismissed_at"] = now
        # A readable table says which holders are actually there; an unreadable one can only be
        # answered by the window, so all three are asked and the driver reports what existed.
        targets = [name for name in SPLASH_HOLDERS if not readable or table.get(name)]
        for name in targets:
            try:
                killed, stale = _splash_pids(self._kill(name))
            except Exception as error:               # noqa: BLE001 - the splash never fails a launch
                self.receipt["errors"].append({"name": name, **_splash_error(error)})
                continue
            if killed:
                entry = {"name": name, "pids": killed}
                if stale:
                    entry["stale"] = stale
                self.receipt["killed"].append(entry)
            if stale and not killed:
                self.receipt["stale"].append({"name": name, "pids": stale})


class _OfflineContinue:
    """Press EA's offline splash button so a firewalled box can still reach the game (JR 2026-11-29).

    PC-2 runs Madden behind a firewall around EA's processes, so EA cannot connect, the shared RTP
    splash shows **`Continue with local data`**, and the game never starts until that button is
    pressed (`PC2_RUNBOOK.md` §3, measured 2026-11-20). The press cannot be a key: `find_window`
    refuses any window whose owner is not `Madden27.exe`, and the splash belongs to
    `EALaunchHelper.exe` — so this rides the launch's own window wait and asks the driver to click
    the words it OCRs on that window (`win_agent click`), which places the pointer itself because a
    background process cannot rely on focus.

    **It is off by default** (audit-cp M-2953 H2): `enabled` is False unless
    `MU_PILOT_OFFLINE_CONTINUE=1` is set **and** the box reports `MU_BOX=pc2`. A disabled instance
    calls neither the window read nor the click, and its receipt says `skipped: "not enabled"`, so a
    PC-1 launch can never emit the click argv.

    **It is bounded and quiet.** At most `attempts` presses, at least `gap` seconds apart, only while
    no game window exists; a splash that refuses to move is recorded and the launch keeps waiting on
    its own budget. `--keep-splash` skips it (that flag asks for the splash as evidence), a
    `--dry-run` skips it, and every read and press goes through the run's own driver, so a scripted
    driver answers both and nothing real is clicked.

    **The receipt is the click's own account of itself** (audit-cp M-2953 M2): each attempt carries
    the route, the root `hwnd`/title/exe/pid under the point, the matched phrase box, its distance to
    the anchor and the post-click recapture, and the receipt-level fields hold the last successful
    click's. `clicked` is True only when the press landed **and** the recapture no longer read the
    phrase, so coordinates alone never count as a press that worked; `skipped` is cleared as soon as
    an attempt is made, so one receipt can never say both "skipped" and "clicked". An instance that
    was **never polled** (a refusal or a driver failure before the window wait) says
    `skipped: "not polled"`: `None` means "a press was attempted" and must not stand for a wait that
    never ran (audit-cp M-3141 LOW-1). A poll that ran without pressing says its own reason instead
    of leaving "not polled" behind on an enabled box (audit-cp M-3177 R2): `"game window up"`,
    `"no attempts left"`, `"waiting for the gap"` and `"window read failed"`.
    """

    def __init__(self, windows=None, click=None, keep=False, dry_run=False,
                 attempts=OFFLINE_CLICK_ATTEMPTS, gap=OFFLINE_CLICK_GAP_S, clock=None,
                 title=OFFLINE_SPLASH_TITLE, phrase=OFFLINE_CONTINUE_PHRASE,
                 enabled=True, skipped=None, skipped_why=None):
        self.enabled = bool(enabled)
        self.keep = bool(keep)
        self.dry_run = bool(dry_run)
        self.attempts_max = int(attempts)
        self.gap = float(gap)
        self._clock = clock or time.monotonic
        self._windows = windows or (lambda: [])
        self._click = click or (lambda: {"ok": True, "clicked": None})
        self._last_at = None
        self._skipped = skipped or "not enabled"
        self._skipped_why = skipped_why
        self.receipt = {
            "title": title, "phrase": phrase, "attempts": [], "clicked": False,
            # `None` elsewhere means "a press was attempted", so an instance that was never polled
            # (a refusal or a driver failure before the wait) says so instead of reading as one
            # (audit-cp M-3141 LOW-1); the first attempt clears it (M-2953 M2).
            "skipped": "not polled", "errors": [],
        }

    def poll(self, game_window=False):
        if self.receipt["clicked"]:
            return
        if not self.enabled:
            self.receipt["skipped"] = self._skipped
            if self._skipped_why:
                self.receipt["skipped_why"] = self._skipped_why
            return
        if self.dry_run:
            self.receipt["skipped"] = "dry run"
            return
        if self.keep:
            self.receipt["skipped"] = "--keep-splash"
            return
        if game_window:
            # The poll ran and found the game already up: there is nothing to press, and saying
            # "not polled" here would hide that on PC-2 (audit-cp M-3177 R2).
            self.receipt["skipped"] = "game window up"
            return
        if len(self.receipt["attempts"]) >= self.attempts_max:
            self.receipt["skipped"] = "no attempts left"
            return
        now = self._clock()
        if self._last_at is not None and now - self._last_at < self.gap:
            self.receipt["skipped"] = "waiting for the gap"
            return
        try:
            splash = self._windows()
        except Exception as error:                    # noqa: BLE001 - a failed read never fails a launch
            self.receipt["errors"].append(_splash_error(error))
            self.receipt["skipped"] = "window read failed"
            return
        if not splash:
            self.receipt["skipped"] = "no offline splash"
            return
        self._last_at = now
        # An attempt is being made: the earlier "no offline splash" cannot stand beside a press.
        self.receipt["skipped"] = None
        self.receipt.pop("skipped_why", None)
        at = datetime.datetime.now().isoformat(timespec="seconds")
        try:
            out = self._click()
        except Exception as error:                    # noqa: BLE001 - a refused click is recorded
            detail = _splash_error(error)
            self.receipt["attempts"].append({"at": at, "clicked": None, "error": detail})
            self.receipt["errors"].append(detail)
            self.receipt["refused"] = str(getattr(error, "args", ("",))[0])[:300]
            return
        out = out if isinstance(out, dict) else {}
        post = out.get("post_click") if isinstance(out.get("post_click"), dict) else None
        entry = {"at": at, "clicked": out.get("clicked"), "route": out.get("route"),
                 "matched": out.get("matched"), "box": out.get("box"),
                 "anchor_px": out.get("anchor_px"), "anchors": out.get("anchors"),
                 "hwnd": out.get("hwnd"), "root_title": out.get("root_title"),
                 "exe": out.get("exe"), "pid": out.get("pid"),
                 "window": (out.get("window") or {}).get("title")
                 if isinstance(out.get("window"), dict) else out.get("window"),
                 "post_click": post}
        self.receipt["attempts"].append(entry)
        for key in ("hwnd", "root_title", "exe", "pid", "anchor_px", "matched", "box", "route",
                    "anchors"):
            if out.get(key) is not None:
                self.receipt[key] = out.get(key)
        # The outcome, not the coordinates: a press counts only when the dialog stopped reading its
        # own phrase on the recapture. A press that took nothing stays recorded and is retried after
        # the gap; an unreadable recapture (`None`) proves nothing and is not a click either.
        if out.get("clicked") and post is not None and post.get("phrase_still_reads") is False:
            self.receipt["clicked"] = True
            self.receipt["clicked_at"] = at
        elif out.get("clicked"):
            entry["confirmed"] = False


def offline_continue_optin(box=None):
    """Whether this box may press the offline splash's button, and the reason when it may not.

    `(enabled, why)`. Off unless `MU_PILOT_OFFLINE_CONTINUE=1` **and** `MU_BOX=pc2` (audit-cp
    M-2953 H2): PC-1 is online and carries most of the agent terminals, so a press there could only
    be a misclick. `why` is recorded as `splash.offline_continue.skipped_why`.

    Both keys are read through `env()` — the process environment first, then the project `.env` —
    because `PC2_RUNBOOK.md` §7 documents them as either exported or set in `.env` (audit-cp LOW-2:
    reading `os.environ` alone made the `.env` line a lie; it failed safe, but misled). An explicit
    `box` argument still wins, so a caller can ask about another box without touching the
    environment."""
    if env(OFFLINE_CONTINUE_ENV, "").strip() != "1":
        return False, f"{OFFLINE_CONTINUE_ENV} is not 1"
    machine = (env("MU_BOX") if box is None else box) or ""
    if machine.strip().lower() != OFFLINE_CONTINUE_BOX:
        return False, f"this box is {machine.strip() or 'unset'}, not {OFFLINE_CONTINUE_BOX}"
    return True, None


def _wait_window(pilot, timeout, poll=3.0, deadline=None, manager_running=None,
                 grace=MANAGER_EXIT_GRACE, stall=LAUNCH_STALL, manager_progress=None, splash=None,
                 dependency_probe=None, offline=None):
    """Wait for Madden's window, and stop early when the Mod Manager has given up on it.

    `manager_running` is the process poller for MMCModManager.exe when **this run started it**
    (`None` when there is no manager to watch): the manager applies the pack and then hands the
    launch to EA Desktop, so once it has been seen running and is then gone with no Madden window,
    the launch was dropped. Waiting out the rest of `--launch-timeout` (600 s on a pack switch,
    M-1783: MMC exited at ~13:36 and ~6.5 of the 10 minutes were spent on a window that could not
    come) is replaced by `grace` seconds, then a stop naming the thing to check — the EA client
    and its launch helper — with EA's own log tail folded in (`ea_launch_diagnosis`).

    The early stop never fires while the manager is still working (a pack switch copies ~4.3 GB),
    never before the manager has been seen at all (a slow start is the launch budget's business,
    and a machine that cannot read tasklist reads a manager that is always gone), and never when
    the window appears inside the grace — a manager that legitimately exits after starting the
    game is the ordinary case and returns the window, not a stop.

    **A manager that is alive but makes no progress is the other failure** (Tier T, M-1838): MMC
    waited on its own unapproved elevation with an empty `ModData\\<pack>` and nothing changed for
    20 minutes. With `stall` seconds (`--launch-stall`) and a `manager_progress` probe (default
    `manager_progress(pack)`, passed by `_start_madden`), the wait samples what the manager is
    writing and what its windows show; a changed sample resets the clock, an unchanged one for
    `stall` seconds stops as a hand-back naming the elevation. It never fires with no probe or no
    readable sample: there is then nothing to judge the manager by, and the launch budget rules.

    **The stall says who owns the window it is waiting on** (MADDEN_FAILURES.md §6 item 3,
    2026-11-24): this wait's own window sample is the *game's*, so a dialog belonging to a program
    the launch depends on (MMC's `Update Profile SDK`, EA's permissions dialog) is invisible to it,
    and the stop then guessed the elevated symlink step while MMC was waiting on its own window.
    `dependency_probe` (default `dependency_windows`, read once on the stop) supplies
    `{process: [titles]}` and the stop names any titled window as a person-needed hint. Still a
    report: no key is pressed on a window outside Madden's.

    **`splash` is the EA splash dismissal** (`_SplashWatch`, JR 2026-11-19): each poll of this wait
    first reads the process table, so the very poll that sees `Madden27.exe` kills the splash
    holders. The wait's own budget is the whole bounded wait; nothing is started or delayed for it.
    """
    end = deadline if deadline is not None else pilot.clock() + timeout
    seen_running = False
    gone_since = None
    last_sample = None
    stalled_since = None
    while True:
        out = pilot._call(["windows", "--title", pilot.title])
        wins = out.get("windows", [])
        sample = _stall_sample(manager_progress, wins)
        # The Mod Manager's own window carries "(Madden NFL 27™)" in its title and, started by the
        # elevated launch task, is not a window the pilot may act on: only Madden27.exe counts as
        # the game. A window whose owning exe is unknown stays eligible, so a driver that reports
        # no exe (and the fake drivers in tests) still works (P4-06, 2026-11-13).
        game = [w for w in wins if (w.get("exe") or "").lower() == "madden27.exe"]
        if splash is not None:
            # The dismissal rides this poll: the moment the game exists — by exe name, or by a
            # window it owns — the splash holders are killed (JR 2026-11-19). It records on the
            # watch's receipt and never raises here.
            splash.poll(game_window=bool(game))
        if offline is not None:
            # The other half of the same poll: while no game window exists, the offline splash's
            # `Continue with local data` is pressed (JR 2026-11-29). Bounded inside, and its receipt
            # is merged into `splash` by the caller.
            offline.poll(game_window=bool(game))
        if game:
            wins = game
        else:
            wins = [w for w in wins if not (w.get("exe") or "").strip()]
        wins = [w for w in wins if not w.get("minimized")] or wins
        if wins:
            return wins[0]
        now = pilot.clock()
        if now >= end:
            _no_window_stop(pilot, f"no {pilot.title!r} window after {timeout}s")
        if manager_running is not None:
            if manager_running():
                seen_running, gone_since = True, None
                if stall and sample is not None:
                    if sample != last_sample:
                        last_sample, stalled_since = sample, now
                    elif stalled_since is not None and now - stalled_since >= stall:
                        _manager_stall_stop(pilot, now - stalled_since, sample,
                                            helpers=_dependency_window_sample(dependency_probe))
            elif seen_running:
                if gone_since is None:
                    gone_since = now
                elif now - gone_since >= grace:
                    _no_window_stop(
                        pilot,
                        f"MMC Mod Manager exited {int(round(now - gone_since))}s ago and no "
                        f"{pilot.title!r} window appeared: it finished the pack and handed the "
                        f"launch to EA Desktop, so check the EA client and its launch helper "
                        f"(EALauncher.log / EALaunchHelper.log under the EA Desktop Logs folder) "
                        f"before retrying — the Mod Manager itself exited cleanly",
                    )
        pilot.sleep(poll)


def _stall_sample(probe, windows):
    """One manager-progress sample: what it writes plus the titles it shows, or None when unreadable.

    The window titles are part of it because the Tier T manager put up a modal `Frosty Mod Manager`
    dialog: the dialog appearing is one more change, and then nothing changes at all. The probe is a
    plain callable so `_wait_window`'s own tests drive it without a filesystem."""
    if probe is None:
        return None
    try:
        written = probe()
    except Exception:                    # noqa: BLE001 - a failed probe is "nothing to watch", never a stop
        return None
    if written is None:
        return None
    return (tuple(written), tuple(str(w.get("title") or "") for w in windows))


def _manager_stall_stop(pilot, stalled, sample, helpers=None):
    """Stop a launch whose live Mod Manager has made no progress for `--launch-stall` seconds.

    M-1838 is the reason the elevation is named: MMC's elevated symlink step reported "The
    operation was canceled by the user", the manager then sat on a modal dialog, and the launch was
    not failing but *asking JR for a permission*. In `boot-game` this stop is the designed
    hand-back (exit 2); `launch` reports the same reason as a stop. The sample travels on the stop's
    `info` so the hand-back records what was watched, not just that time passed.

    **`helpers` is what the launch's other programs show** (`dependency_windows`). When one of them
    holds a titled window, that window — not `ModData` — is what the launch is waiting on, so the
    message names it, says a person is needed at the PC, and stops asserting the elevation: what it
    can say is what was seen (`applied: null`, a fingerprint that never moved, the window's title).
    Nothing is pressed on it; the status stays `Stuck` so no caller retries or presses either
    (measured 2026-11-24, MADDEN_FAILURES.md §6 item 3: MMC's `Update Profile SDK` dialog)."""
    written, titles = sample
    showing = next((title for title in titles if title), "")
    detail = f"it has written nothing under ModData for {int(round(stalled))}s"
    if showing:
        detail += f" and its window still reads {showing!r}"
    named = dependency_window_names(helpers)
    next_text = ("approve MMC's elevation prompt (or start MMC as administrator, apply the pack "
                 "yourself), then launch again")
    if named:
        # The observation, not the guess: what the tree actually held (the 2026-11-24 run's own
        # receipt read `files: 1`, so "written nothing" would have been false) and what else is up.
        seen = ("nothing under ModData could be read"
                if not written else f"its pack tree under ModData held {int(written[0])} file(s) "
                                    f"with no new write")
        if showing:
            seen += f", and its window still reads {showing!r}"
        who = "; ".join(f"{DEPENDENCY_LABELS.get(process.casefold(), process)} has a window open: "
                        f"{title!r}" for process, title in named)
        next_text = ("answer that window (MMC's own Next/OK is MMC's to press, not the pilot's), "
                     "or approve MMC's elevation prompt (or start MMC as administrator, apply the "
                     "pack yourself), then launch again")
        reason = (f"MMC Mod Manager is alive but has made no progress for {int(round(stalled))}s "
                  f"({seen} for that time) — and {who}. That window is not Madden's, so the pilot "
                  f"will not press it: a person is needed at the PC. Nothing here proves a ModData "
                  f"leftover — no applied-mod receipt was verified for this launch (the receipt's "
                  f"`applied` stays null) and the pack tree's fingerprint never moved — the manager "
                  f"is simply waiting on its own window. {next_text[0].upper()}{next_text[1:]}")
    else:
        reason = (f"MMC Mod Manager is alive but has made no progress for {int(round(stalled))}s "
                  f"({detail}): it is waiting on its own prompt — most often the elevated symlink "
                  f"step, which reports 'The operation was canceled by the user' when the elevation "
                  f"is not approved. {next_text[0].upper()}{next_text[1:]}")
    try:
        pilot.stop(reason, Stuck)
    except PilotStop as error:
        error.info["launch_stall"] = {
            "seconds": int(round(stalled)),
            "files": int(written[0]) if written else None,
            "windows": list(titles),
            # The launch's other programs, read unfiltered so a dialog outside Madden is named:
            # None means the list could not be read, never "nothing is open".
            "dependency_windows": helpers,
            "next": next_text,
        }
        raise


def _no_window_stop(pilot, reason):
    """Stop a launch with no window, carrying EA's own log tail when it can be read.

    The stop is unchanged (it writes stop.json, sends its alert and raises `Stuck`); the diagnosis
    is added to the raised stop's info on the way out, so `boot_game`'s hand-back and the batch
    wrapper both report it. It is read-only and best-effort: no log, no field."""
    try:
        pilot.stop(reason, Stuck)
    except PilotStop as error:
        try:
            diagnosis = ea_launch_diagnosis()
        except Exception:                 # noqa: BLE001 - a diagnosis never replaces the stop
            diagnosis = None
        if diagnosis:
            error.info["launch_diagnosis"] = diagnosis
        raise


def ea_log_dir():
    """The EA Desktop log directory: `MU_EA_LOG_DIR`, else the Windows user's own.

    The saves folder already names that user (`/mnt/c/Users/<name>/Documents/Madden NFL 27/saves`),
    so the logs are found without asking the operator; a machine with no such path returns None
    and the hand-back simply omits the diagnosis."""
    override = os.environ.get(EA_LOG_DIR_ENV)
    if override:
        return Path(override)
    parts = Path(saves_dir()).parts
    for i, part in enumerate(parts):
        if part.lower() == "users" and i + 1 < len(parts):
            return Path(*parts[:i + 2], *EA_LOG_SUBDIR)
    return None


def ea_launch_diagnosis(directory=None, files=EA_LOG_FILES):
    """Best-effort, read-only tail of EA's own launch logs, or None when there are none.

    M-1783: EA Desktop in Seat 1 was signed in and `criticalOffline` — no window at all — and when
    MMC's launch reached it the helper sent `GameLaunch` to BGS, set `rtpLaunchPending` and never
    got anything back before its own 20 s timeout. Nothing on the box reports that state, so the
    evidence is in these logs after the failure. Read-only: no write, no key, no stop, and a log
    that cannot be read is simply absent. See MADDEN_PILOT.md §5.4 for why a pre-run "is EA
    launchable?" check is not the answer."""
    root = Path(directory) if directory is not None else ea_log_dir()
    if root is None or not root.is_dir():
        return None
    present = []
    for name in files:
        path = root / name
        try:
            if path.is_file():
                present.append((path.stat().st_mtime, path))
        except OSError:
            continue
    if not present:
        return None
    mtime, path = max(present, key=lambda item: item[0])
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return None
    lines = [line.strip() for line in text.splitlines()[-EA_LOG_TAIL_LINES:]]
    hits = [line for line in lines if line and any(t in line.lower() for t in EA_LOG_TOKENS)]
    return {"dir": str(root), "file": str(path),
            "mtime": datetime.datetime.fromtimestamp(mtime).isoformat(timespec="seconds"),
            "lines": [line[:EA_LOG_LINE_MAX] for line in hits[-EA_LOG_MATCH_LINES:]]}



def _launch_grace(value):
    """`--launch-grace` as a whole number of seconds, or ``(None, why)``.

    Validated like the launch budgets (audit-h5 F2): `nan`/`inf`/`<= 0` and anything that is not a
    number are refused before the saves folder, the manager or a key is touched, and a grace under
    `MANAGER_GRACE_MIN` is too short to cover EA's own window hand-off."""
    try:
        grace = int(value)
    except (TypeError, ValueError, OverflowError):
        return None, f"--launch-grace must be a whole number of seconds, not {value!r}"
    if grace < MANAGER_GRACE_MIN:
        return None, (f"--launch-grace {grace}s is too short to cover the EA launch hand-off "
                      f"({MANAGER_GRACE_MIN} s minimum)")
    return grace, None


def _launch_stall(value):
    """`--launch-stall` as a whole number of seconds, or ``(None, why)``.

    The manager-alive-no-progress cap (M-1838) is a budget like the other two, so it is validated
    before the saves folder, the manager or a key is touched. It is refused under
    `LAUNCH_STALL_MIN`: a shorter one could cut a genuine pack copy (thousands of files) short."""
    try:
        stall = int(value)
    except (TypeError, ValueError, OverflowError):
        return None, f"--launch-stall must be a whole number of seconds, not {value!r}"
    if stall < LAUNCH_STALL_MIN:
        return None, (f"--launch-stall {stall}s is too short to tell a working pack copy from a "
                      f"manager waiting on a prompt ({LAUNCH_STALL_MIN} s minimum)")
    return stall, None


def _load_stall(value):
    """`--load-stall` as a whole number of seconds, or ``(None, why)``.

    Validated like the launch budgets, before the saves folder, the manager or a key is touched.
    Refused under `LOAD_STALL_MIN`: the measured healthy cold boot is ~25 s, so anything shorter is
    a guess that would cut a slow disk's load short."""
    try:
        stall = int(value)
    except (TypeError, ValueError, OverflowError):
        return None, f"--load-stall must be a whole number of seconds, not {value!r}"
    if stall < LOAD_STALL_MIN:
        return None, (f"--load-stall {stall}s is too short to tell a slow load from a hung one "
                      f"({LOAD_STALL_MIN} s minimum)")
    return stall, None


# ------------------------------------------------------------------------------ the preflight
def pilot_machine(pilot=None):
    """The box a run is on: the pilot's own once-resolved name, else this process's.

    `MU_PILOT_MACHINE` (else the host, `win.machine_name`) is resolved once per pilot — a stepped
    call reloads its pilot, and every call on one box answers the same name — so a job can stamp
    `result.json`, `handback.json` and the preflight without asking anything per artefact."""
    return getattr(pilot, "machine", None) or win.machine_name()


def machine_evidence():
    """Whether this process may judge the machine. False under pytest, which never touches JR's PC.

    The preflight's probes are injected in a test (the same rule `navigate._madden_identity`
    follows), so a unit test proves every check against fakes and a test run can never read a live
    process list, window list or EA log by accident."""
    return not win.under_test()


def _tasklist():
    """`tasklist.exe`, resolved for the M-1331 trap: a bare name is not on WSL's default PATH."""
    found = shutil.which("tasklist.exe")
    if found:
        return found
    return TASKLIST_FALLBACK if os.path.exists(TASKLIST_FALLBACK) else "tasklist.exe"


def process_running(names, runner=None):
    """``{name: bool}`` for each image name in `names`, or None when the process list is unreadable.

    One `tasklist /FO CSV /NH` call for the whole preflight, read-only, and None — never a guess —
    on a machine that cannot run tasklist (a Linux box, CI, a test)."""
    names = list(names)
    if not machine_evidence():
        return None
    try:
        out = (runner or subprocess.run)([_tasklist(), "/FO", "CSV", "/NH"],
                                        capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(out, "returncode", 0) not in (0, None):
        return None
    seen = set()
    for line in (getattr(out, "stdout", "") or "").splitlines():
        first = line.split(",", 1)[0].strip().strip('"').casefold()
        if first:
            seen.add(first)
    return {name: name.casefold() in seen for name in names}


def _window_list(caller=None):
    """The driver's own visible-window list, or None when it cannot be read.

    One call with no title filter, so every program's windows are in it — the launch stall needs
    the windows of programs that are not the game. Read-only: nothing is focused or pressed."""
    if not machine_evidence():
        return None
    try:
        out = (caller or win.call)(["windows"])
    except Exception:                         # noqa: BLE001 - unreadable is not a refusal
        return None
    windows = out.get("windows") if isinstance(out, dict) else None
    return windows if isinstance(windows, list) else None


def _windows_by_exe(process_name, caller=None):
    """`[(title, minimized)]` for the visible windows owned by `process_name`, or None if unreadable.

    `win.call(["windows"])` is the driver's own list (title, exe, minimized), so the preflight reads
    the same evidence a driving session sees. A window whose owning exe cannot be read is not
    claimed by any process name: the check only says what it can prove."""
    windows = _window_list(caller)
    if windows is None:
        return None
    wanted = str(process_name).casefold()
    found = []
    for w in windows:
        exe = _exe_base_of(w)
        if exe == wanted:
            found.append(((w.get("title") or "").strip(), bool(w.get("minimized"))))
    return found


def _exe_base_of(window):
    """A window's owning executable, lower-cased and without a path, or "" when it cannot be read."""
    return str(window.get("exe") or "").replace("\\", "/").rsplit("/", 1)[-1].casefold()


def dependency_windows(names=LAUNCH_DEPENDENCY_PROCESSES, caller=None, windows=None):
    """`{process: [title, ...]}` for the launch's own helpers — visible windows only — or None.

    The processes a launch hands off between are not the game, so `_wait_window`'s own sample
    (`windows --title <game>`) never sees them: on 2026-11-24 MMC sat on its `Update Profile SDK`
    dialog and the stall reported `windows: []` while the launch was waiting on exactly that
    window (MADDEN_FAILURES.md §6 item 3). This reads the driver's **unfiltered** window list and
    keeps the titles each helper owns, so the stop can name the window and say a person is needed.
    Only windows with a title are kept — an untitled handle is not evidence a human is looking at
    anything — and a list that cannot be read is None, never an empty answer.

    **Reporting only.** These windows are not windows the pilot may act on: the rule that it acts
    on `Madden27.exe`'s own window alone is unchanged, and nothing here focuses or presses."""
    listed = _window_list(caller) if windows is None else windows
    if listed is None:
        return None
    wanted = {str(name).casefold(): str(name) for name in names}
    found = {str(name): [] for name in names}
    for w in listed:
        name = wanted.get(_exe_base_of(w))
        if name is None:
            continue
        title = (w.get("title") or "").strip()
        if title:
            found[name].append(title)
    return found


def dependency_window_names(helpers):
    """`[(process, title)]` from a `dependency_windows` sample, in the sample's own order."""
    if not isinstance(helpers, dict):
        return []
    return [(str(process), str(title)) for process, titles in helpers.items()
            for title in (titles or []) if str(title).strip()]


def _dependency_window_sample(probe=None):
    """A `{process: [titles]}` sample for a stall stop, or None when there is nothing to read."""
    try:
        found = (probe or dependency_windows)()
    except Exception:                         # noqa: BLE001 - a probe never ends a run by itself
        return None
    return found if isinstance(found, dict) else None


def ea_main_window(process_name=EA_PROCESS, caller=None):
    """EA Desktop's own main window title: `""` when it has none, None when unreadable.

    M-1783's stuck client was signed in with **no window at all** (`MainWindowTitle` empty), so
    "no window" is an answer the check can act on; a list it cannot read is not."""
    windows = _windows_by_exe(process_name, caller)
    if windows is None:
        return None
    for title, minimized in windows:
        if title and not minimized:
            return title
    return ""


def ea_critical_offline(directory=None):
    """`{"value": bool, "file": str}` from EA's newest log's own `criticalOffline` field, or None.

    The field is what the launch helper and `EADesktop.log` both write (2026-11-16: the helper
    carried `"authenticated":false,"criticalOffline":true`; the client's own log read
    `authenticated:true, criticalOffline:true`). It is the last reading in the tail that counts —
    a client that recovered writes `false` afterwards. Read-only: no file is created or changed."""
    if not machine_evidence():
        return None
    root = Path(directory) if directory is not None else ea_log_dir()
    if root is None or not root.is_dir():
        return None
    files = []
    for name in EA_LOG_FILES:
        path = root / name
        try:
            if path.is_file():
                files.append((path.stat().st_mtime, path))
        except OSError:
            continue
    for _, path in sorted(files, reverse=True):
        try:
            lines = path.read_text(errors="replace").splitlines()[-PREFLIGHT_LOG_LINES:]
        except OSError:
            continue
        for line in reversed(lines):
            flat = re.sub(r"\s+", "", line).lower()
            if '"criticaloffline":' in flat:
                value = flat.split('"criticaloffline":', 1)[1].startswith("true")
                return {"value": value, "file": str(path)}
    return None


def _recent_files(root, patterns, limit=EA_OFFLINE_FILES_MAX, fresh_s=None, now=None):
    """The existing files under `root` matching `patterns`, newest first, bounded, or `[]`.

    Read-only and cheap: EA's own folders hold a handful of logs and config files, and a probe
    that cannot list them is simply no evidence (never a refusal). `fresh_s` keeps only files
    written within that many seconds — a log nobody has written for half an hour says nothing
    about the client's state now."""
    if root is None:
        return []
    now = time.time() if now is None else now
    found = {}
    for pattern in patterns:
        try:
            matches = list(root.glob(pattern))
        except (OSError, ValueError):
            continue
        for path in matches:
            try:
                if not path.is_file():
                    continue
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if fresh_s is not None and now - mtime > fresh_s:
                continue
            found[path] = mtime
    return [path for path, _ in sorted(found.items(), key=lambda item: item[1], reverse=True)[:limit]]


def offline_marker_value(line, keys=None):
    """The boolean the last offline-mode marker on a log or config line states, or None.

    EA writes `"offline": true` beside `"criticalOffline": true` in the same telemetry event, so the
    key has to be matched whole: `criticalOffline` is a different field (M-1917's caveat) and never
    decides offline mode. `keys` restricts the markers to the keys the caller's **source**
    documents (`EA_OFFLINE_LOG_KEYS` for a log, `EA_OFFLINE_CONFIG_KEYS` for a config), so a
    generic `offline` flag in some config file cannot refuse a healthy client (audit-codex P3).
    JSON and plain `key: value` markers are both read, and the last marker **in the line's own text
    order** wins, whichever shape it is written in; a marker with no recognisable value says
    nothing."""
    text = str(line)
    wanted = {str(key).lower() for key in (keys or EA_OFFLINE_LOG_KEYS + EA_OFFLINE_CONFIG_KEYS)}
    found = []
    for regex in (_EA_OFFLINE_KEY_RE, _EA_OFFLINE_PLAIN_RE):
        for match in regex.finditer(text):
            if match.group("key").lower() in wanted:
                found.append((match.start(), match.group("value").lower()))
    if not found:
        return None
    last = max(found)[1]
    for word, value in EA_OFFLINE_WORDS:
        if last == word:
            return value
    return None


def _last_offline_reading(paths, keys=None):
    """`(value, path)` for the last offline-mode marker across `paths`, newest file first, or None.

    The last reading wins the way `ea_critical_offline`'s does: a client that came back online
    writes `false` after the `true` that put it there."""
    for path in paths:
        try:
            lines = path.read_text(errors="replace").splitlines()[-PREFLIGHT_LOG_LINES:]
        except OSError:
            continue
        for line in reversed(lines):
            value = offline_marker_value(line, keys=keys)
            if value is not None:
                return value, path
    return None


def ea_offline_mode(directory=None, config_root=None):
    """EA Desktop's offline-mode evidence, or None when nothing readable says anything.

    JR's measurement (2026-11-18, M-1917): offline mode on leaves `EALaunchHelper.exe`'s shared RTP
    splash over Madden for the whole session, so this is the state a preflight should catch. Two
    read-only sources, strongest first:

    * the client's own log — `EADesktop*.log` and `IGO_EADesktop_<pid>.log` in the EA Desktop
      `Logs` folder (`MU_EA_LOG_DIR`, else the Windows user the saves folder names): EA writes
      `"offline": true|false` on its telemetry events, and the **last** reading in the newest file
      that has one wins. Only a log written within `EA_OFFLINE_FRESH_S` (30 min) counts, so a stale
      `true` from a session that ended cannot refuse a healthy client.
    * the client's config under `AppData\\Local\\Electronic Arts\\EA Desktop\\` (JSON/ini/cfg), for
      a build that writes an `offlineMode`/`isOffline` setting rather than logging it. A bare
      `offline` key there is not this setting and is ignored (audit-codex P3).

    The expected `Logs` path is what names the Windows user, so the **config is still looked for
    when the `Logs` folder does not exist** (a client that has logged little or nothing has a
    config worth reading). The answer's `file` names the file it was read from.

    **The helper's `rtp_shared_splash` / `Shared RTP splash` lines are deliberately not a source**:
    measured on this box 2026-11-18, the gate is `true` and `Splash window started` is logged on
    every launch, including online ones whose own event says `"offline":false`, so treating the
    splash as offline mode would refuse healthy runs.

    Returns `{"value": bool, "evidence": str, "source": "log"|"config", "file": str}`, or None
    when no source can be read or none carries a marker: **no evidence is a pass**, never a
    refusal. Nothing is written, created or started."""
    if not machine_evidence():
        return None
    logs = Path(directory) if directory is not None else ea_log_dir()
    if logs is not None and logs.is_dir():
        reading = _last_offline_reading(
            _recent_files(logs, EA_OFFLINE_LOG_GLOBS, fresh_s=EA_OFFLINE_FRESH_S),
            keys=EA_OFFLINE_LOG_KEYS)
        if reading is not None:
            value, path = reading
            return {"value": value, "source": "log", "file": str(path),
                    "evidence": f"EA Desktop's own log ({Path(path).name}) states offline mode "
                                f"{str(value).lower()}"}
    root = Path(config_root) if config_root is not None else (
        logs.parent if logs is not None else None)
    if root is not None and root.is_dir():
        reading = _last_offline_reading(_recent_files(root, EA_OFFLINE_CONFIG_GLOBS),
                                        keys=EA_OFFLINE_CONFIG_KEYS)
        if reading is not None:
            value, path = reading
            return {"value": value, "source": "config", "file": str(path),
                    "evidence": f"EA Desktop's own config ({Path(path).name}) states offline "
                                f"mode {str(value).lower()}"}
    return None


def offline_detail(info):
    """A preflight row's detail for `ea_offline_mode`'s answer (or an injected one).

    `offline_mode` is True/False/None (None: nothing readable says anything); the evidence line and
    the file it came from ride beside it so `result.json` says what the refusal was based on."""
    if info is None:
        return {"offline_mode": None, "evidence": None, "file": None, "source": None}
    if isinstance(info, dict):
        value = info.get("value")
        return {"offline_mode": None if value is None else bool(value),
                "evidence": info.get("evidence"), "file": info.get("file"),
                "source": info.get("source")}
    return {"offline_mode": bool(info), "evidence": None, "file": None, "source": "injected"}


def session_state(line):
    """The `DesktopFSM` state one EA client log line moves **to**, lowercased, or None.

    The only session evidence that survives contact with JR's real logs (audit-c1 F1, M-2051):
    `DesktopFSM[tempOffline]: state changed: tempOffline -> awaitingAuthentication`, then
    `…: state changed: awaitingAuthentication -> authenticated` after a sign-in."""
    match = EA_SESSION_FSM_RE.search(str(line))
    return match.group("to").lower() if match else None


def session_dead_token(line):
    """Whether one EA client log line is the dead-refresh-token failure (`"code":100105`)."""
    flat = re.sub(r"\s+", "", str(line)).lower()
    return any(marker in flat for marker in EA_SESSION_DEAD_TOKEN_MARKERS)


def ea_session_state(directory=None):
    """EA Desktop's signed-in evidence from its own newest client log, or None when nothing says.

    tier-t-retry's measurement (2026-11-18, M-2011) is the whole reason this exists: the client
    passed `ea-client` (`offline: false`, a main window present) and `ea-offline-mode`, and still
    could not launch a game, because its refresh token was dead. Three launches spent 120 s each
    finding that out. The evidence is EA's own: `EADesktop*.log` in the EA Desktop `Logs` folder
    (`MU_EA_LOG_DIR` overrides), scanned newest file first.

    **What decides, and what does not (audit-c1 F1 on `4739eadd`, M-2051/M-2064).** `has-auth:` is
    never a signal: every launch logs `has-auth:[false]`, signed in or not, so any test on it
    refuses healthy clients and re-breaks itself on the next run. The probe reads the **last**
    `DesktopFSM[...]: state changed: X -> Y` over the **whole file** (a 400-line tail usually
    misses them) and then:

    * the state is `awaitingAuthentication` and a `"code":100105` line **follows** that state line
      → refused, signing in again is the fix;
    * the state is `authenticated` or `tempOffline` → ok (a signed-in client is fine even when its
      earlier launches logged `has-auth:[false]`, which is every one of them);
    * anything else, or no state line at all → `signed_in: None`, recorded and **not refused**.

    Only a log written within `EA_SESSION_FRESH_S` (30 min) counts: the dead-token client retries
    every 30 minutes, so its log is fresh while it is stuck, and a log nobody has written for
    longer says nothing about the client now. **No readable evidence is a pass**, never a refusal —
    a missing, unreadable, stale or state-free log returns None or a `None` reading and the row is
    `unknown`.

    Returns `{"signed_in": bool|None, "reason": str|None, "state": str|None, "evidence": str,
    "file": str, "source": "log"}`, or None. Nothing is written, created or started."""
    if not machine_evidence():
        return None
    root = Path(directory) if directory is not None else ea_log_dir()
    for path in _recent_files(root, EA_SESSION_LOG_GLOBS, fresh_s=EA_SESSION_FRESH_S):
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        state, at = None, None
        for index, line in enumerate(lines):
            seen = session_state(line)
            if seen is not None:
                state, at = seen, index
        if state is None:
            continue
        if state == EA_SESSION_BLOCKED_STATE:
            later = next(((i, line) for i, line in enumerate(lines[at + 1:], start=at + 1)
                          if session_dead_token(line)), None)
            if later is not None:
                return {"signed_in": False,
                        "reason": f"EA Desktop's state is {state} and its refresh token failed "
                                  f"(100105) after it",
                        "state": state,
                        "evidence": later[1].strip()[:EA_LOG_LINE_MAX], "file": str(path),
                        "source": "log"}
        if state in EA_SESSION_OK_STATES:
            return {"signed_in": True, "reason": None, "state": state,
                    "evidence": lines[at].strip()[:EA_LOG_LINE_MAX], "file": str(path),
                    "source": "log"}
        return {"signed_in": None,
                "reason": f"EA Desktop's last state is {state}, which is not a dead-token refusal",
                "state": state, "evidence": lines[at].strip()[:EA_LOG_LINE_MAX],
                "file": str(path), "source": "log"}
    return None


def session_detail(info):
    """A preflight row's detail for `ea_session_state`'s answer (or an injected one).

    `signed_in` is True/False/None (None: nothing readable says anything); the failing reason, the
    FSM state it read, the log line it came from and the file ride beside it so `result.json` says
    what the refusal — or the pass — read."""
    if info is None:
        return {"signed_in": None, "reason": None, "state": None, "evidence": None, "file": None,
                "source": None}
    if isinstance(info, dict):
        value = info.get("signed_in")
        return {"signed_in": None if value is None else bool(value),
                "reason": info.get("reason"), "state": info.get("state"),
                "evidence": info.get("evidence"),
                "file": info.get("file"), "source": info.get("source")}
    return {"signed_in": bool(info), "reason": None, "state": None, "evidence": None, "file": None,
            "source": "injected"}


def ea_client_state(directory=None, processes=None, window=None, offline=None, caller=None):
    """EA Desktop's launchability evidence: process, main window title and `criticalOffline`.

    `process` is True/False/None (None: the process list is unreadable), `window` is the main
    window's title, `""` for no window, None when the window list is unreadable, and
    `critical_offline` is True/False/None from EA's own log. Nothing here decides anything by
    itself: `machine_preflight` reads the three together, because neither alone separates a
    healthy client from a stuck one (MADDEN_PILOT.md §5.4)."""
    procs = process_running([EA_PROCESS]) if processes is None else processes
    running = None if procs is None else bool(procs.get(EA_PROCESS))
    title = ea_main_window(caller=caller) if window is None else window
    offline_info = ea_critical_offline(directory) if offline is None else offline
    return {"process": running, "window": title,
            "critical_offline": (None if offline_info is None
                                 else bool(offline_info.get("value"))),
            "log": None if not offline_info else offline_info.get("file")}


def ea_helper_state(processes=None):
    """`{"running": bool|None, "madden": bool|None}`: a leftover launch helper, and the game.

    `running` is `EALaunchHelper.exe` in the process list, `madden` is `Madden27.exe`; both are None
    when the list cannot be read, and None never refuses. A helper **with no Madden** is the
    measured leftover of a launch that never completed (M-2011): MMC handed the launch to EA, the
    helper waited its own 60 s watchdog for a launch-complete event and was left running with
    nothing to launch — twice in three launches, invisible to the `mod-manager` check, which looks
    for MMC only."""
    procs = process_running([EA_HELPER, GAME_PROCESS]) if processes is None else processes
    if not isinstance(procs, dict):
        return {"running": None, "madden": None}
    return {"running": bool(procs.get(EA_HELPER)), "madden": bool(procs.get(GAME_PROCESS))}


def pack_state(pack, reader=None, moddata=None, install=None):
    """What the manager's own config says about `pack`, and the ModData state it is about to touch.

    `present` is the answer that matters: `-launch <pack>` refuses a pack the config does not hold,
    so nothing is applied and no window appears. `packs`/`selected` say which pack the manager has
    selected, and `moddata` (files, newest mtime) says whether this pack's tree already exists —
    `Mu Base` is never written by a run that applies another pack on top of it (M-1838). `active`
    is the pack the game itself reads, from `datapath.old` beside `install`'s exe: the direct route
    needs it because `selected` is not the applied pack (audit-codex P1, M-1995)."""
    if reader is None:
        if not machine_evidence():
            return None
        def reader():
            from pipeline import mod_packs
            path = mod_packs.config_path()
            with open(path, encoding="utf-8-sig") as fh:
                game = json.load(fh)["Games"][mod_packs.GAME_PROFILE]
            return {"config": str(path), "packs": sorted((game.get("Packs") or {})),
                    "selected": (game.get("Options") or {}).get("SelectedPack")}
    try:
        info = reader()
    except (SystemExit, Exception):           # noqa: B014 - `config_path` raises SystemExit
        return None
    if not isinstance(info, dict):
        return None
    packs = [str(name) for name in (info.get("packs") or [])]
    if moddata is not None:
        root = Path(moddata)
    elif install and not os.environ.get(MODDATA_DIR_ENV):
        # The direct route reads the install its own exe names; `MU_MODDATA_DIR` is the documented
        # override and still wins, and the MMC route (no exe) keeps the measured default.
        root = Path(install) / "ModData"
    else:
        root = moddata_dir()
    written = _scan_work(root / str(pack)) if machine_evidence() else None
    return {"pack": pack, "present": str(pack) in packs, "packs": packs,
            "selected": info.get("selected"), "config": info.get("config"),
            "writes_base": str(pack) == DEFAULT_PACK,
            "moddata": None if written is None else {"path": str(root / str(pack)),
                                                     "files": written[0],
                                                     "newest_ns": written[1]},
            "active": applied_pack_name(install) if install else None}


def applied_tree_root(moddata=None, machine=None):
    """The ModData root an applied-tree receipt is read from, or None when this process may not read it.

    `MU_MODDATA_DIR` is the documented override and a test's own tree; without it the pilot's
    measured install path is used, and a process that may not judge the machine (pytest) reads
    nothing — the suite never touches JR's PC (M-2584)."""
    if moddata is not None:
        return Path(moddata)
    if os.environ.get(MODDATA_DIR_ENV):
        return moddata_dir()
    evidence = machine_evidence() if machine is None else machine
    return moddata_dir() if evidence else None


def manager_crashlog(directory=None, since=None, limit=CRASHLOG_LINES):
    """The Mod Manager's own `crashlog*.txt` lines written at or after `since`, newest file last.

    MMC writes its `crashlog.txt` when an apply throws — "One or more errors occurred while
    attempting to load the following mod", or "The operation was canceled by the user" for the
    unapproved elevation step (M-2582). A file whose mtime is older than `since` predates this
    launch and contributes nothing; a launch with no `since` reads none, so a receipt cannot quote
    an unrelated older crash.

    The quote is the **message**, not the stack (audit-c1 F4 on M-2588): the first non-empty line
    is always kept — MMC writes the message there — and of the rest only lines that do not start
    with `at ` or `---`, so the .NET frames neither fill the quote nor push the message out of it.
    """
    if since is None:
        return []
    folder = Path(directory) if directory is not None else Path(manager_dir())
    try:
        found = sorted(folder.glob("crashlog*.txt"))
    except OSError:
        return []
    lines = []
    for path in found:
        try:
            if path.stat().st_mtime_ns < since:
                continue
            text = path.read_text(errors="replace")
        except OSError:
            continue
        non_empty = [line.strip() for line in text.splitlines() if line.strip()]
        if not non_empty:
            continue
        kept = [non_empty[0]]
        kept.extend(line for line in non_empty[1:]
                    if not line.startswith("at ") and not line.startswith("---"))
        lines.extend(f"{path.name}: {line}" for line in kept[:limit])
    return lines[-limit:]


def applied_receipt(pack, config=None, since=None, moddata=None, manager=None, machine=None):
    """Proof, from the applied tree itself, that `pack` is what the game will load (M-2584).

    `pack_fingerprint` reads MMC's **config**: the pack's ordered entries and every enabled
    `.fbmod`'s size and mtime. It says what MMC was asked to apply, never what the game's executor
    actually loaded, so on 2026-11-24 PC-2's `Mu Test` launch matched its config while MMC had
    refused the Franchise Mod and the season ran on base Madden (M-2582, audit-c1 M-2584). The
    applied tree keeps its own receipt, `ModData/<pack>/Data/mods.json`; this reads it and requires

    * the receipt to be there and readable;
    * every **enabled** mod in the config's pack (`config` is `pack_fingerprint`'s answer, whose
      `entry_list` is the pack's own order) to be listed, in that same order, each with a
      `version` — a partial or reordered list is a failed apply, not a pass;
    * no mod the pack does **not** enable (audit-c1 F2 on M-2588): a disabled mod left in the tree
      is applied content the pack does not name, which is the trap of a mod switched off in the
      config but still loaded — the direct route, with no freshness bound, would otherwise pass;
    * its mtime to be at or after `since` (the launch start, within `CLOCK_TOLERANCE_NS`); an
      **older** receipt is this launch's tree only when MMC **reused** the staged pack (audit-c1 F1
      on M-2588) — the pack name matched `datapath.old`, so MMC did not copy the tree again and
      `mods.json` kept its old mtime (`PC2_RUNBOOK.md` §122, M-1266). That is accepted only as an
      exact, ordered, versioned match **and** every enabled `.fbmod` written at or before
      `mods.json` (so a file replaced under the same name is caught) **and** no crashlog line after
      `since`; it records `fresh: False` and `basis: "mmc-reused"`; and
    * no MMC `crashlog*.txt` line written after `since` — a recorded refusal is the failure the
      operator needs to read, so it is carried in `why`, never swallowed.

    `since=None` skips the freshness bound and the crashlog (the direct route, which applies
    nothing itself and proves a pack somebody else applied). Returns `verified` plus `why`; the
    receipt's `mods` is what MMC listed, `missing`/`unordered`/`extra` name the differences, and
    `fresh` says whether the tree was rebuilt for this launch (`None` without a bound)."""
    from pipeline import mod_packs                 # lazy, as every pack reader here is
    receipt = {"pack": str(pack), "since_ns": since, "path": None, "present": False,
               "written_ns": None, "mods": None, "missing": [], "unordered": [],
               "extra": [], "no_version": [], "crashlog": [], "fresh": None, "verified": False,
               "why": ""}
    root = applied_tree_root(moddata, machine=machine)
    if root is None:
        receipt["why"] = ("the applied tree cannot be read in this process (set "
                          f"{MODDATA_DIR_ENV} at the ModData root)")
        return receipt
    tree = mod_packs.applied_mods(pack, root)
    receipt.update({key: tree.get(key) for key in ("path", "present", "written_ns", "mods")})
    if receipt["mods"] is None:
        receipt["why"] = tree.get("why") or f"ModData/{pack}/Data/mods.json is unreadable"
        return receipt
    enabled = _enabled_mod_names(config)
    if enabled is None:
        receipt["why"] = ("the Mod Manager config does not say which mods the pack enables, so the "
                          "applied tree cannot be matched to it")
        return receipt
    names = [Path(str(entry.get("file_name") or "")).name.casefold()
             for entry in receipt["mods"]]
    versions = [entry.get("version") for entry in receipt["mods"]]
    cursor = 0
    for mod in enabled:
        wanted = Path(mod).name.casefold()
        try:
            at = names.index(wanted, cursor)
        except ValueError:
            at = None
        if at is None:
            if wanted in names:
                receipt["unordered"].append(mod)
            else:
                receipt["missing"].append(mod)
            continue
        cursor = at + 1
        if not versions[at]:
            receipt["no_version"].append(mod)
    wanted_all = {Path(mod).name.casefold() for mod in enabled}
    receipt["extra"] = [entry["file_name"] for entry in receipt["mods"]
                        if Path(str(entry.get("file_name") or "")).name.casefold() not in wanted_all]
    if receipt["missing"]:
        receipt["why"] = (f"the applied tree does not list {len(receipt['missing'])} enabled "
                          f"mod(s): {', '.join(receipt['missing'][:4])}")
    elif receipt["unordered"]:
        receipt["why"] = ("the applied tree lists enabled mods out of the pack's order: "
                          + ", ".join(receipt["unordered"][:4]))
    elif receipt["no_version"]:
        receipt["why"] = ("the applied tree gives no version for: "
                          + ", ".join(receipt["no_version"][:4]))
    elif receipt["extra"]:
        receipt["why"] = (f"the applied tree lists {len(receipt['extra'])} mod(s) the pack does not "
                          f"enable: {', '.join(receipt['extra'][:4])}")
    else:
        written = receipt["written_ns"] or 0
        if since is None:
            receipt["fresh"] = None
        else:
            receipt["fresh"] = written + CLOCK_TOLERANCE_NS >= since
            if not receipt["fresh"]:
                newer, unstated = _regrown_mods(config, written)
                if newer is None:
                    receipt["why"] = (
                        "the Mod Manager config gives no mtime for the enabled mods, so a tree "
                        "older than this launch started cannot be shown to be MMC's reuse of it")
                elif newer:
                    receipt["why"] = (
                        f"{receipt['path']} is older than this launch started and "
                        f"{len(newer)} enabled mod file(s) were written after it "
                        f"({', '.join(newer[:4])}), so it is not this launch's apply")
                elif unstated:
                    receipt["why"] = (
                        f"{receipt['path']} is older than this launch started and the enabled "
                        f"mod(s) {', '.join(unstated[:4])} have no mtime in the Mods folder, so "
                        f"MMC's reuse of the tree cannot be shown")
    # A complete list beside a crash MMC wrote after this launch started is a contradiction, and
    # the crash is the one that explains what the operator saw — on a reused tree too.
    receipt["crashlog"] = manager_crashlog(manager, since=since)
    if receipt["crashlog"]:
        if receipt["why"]:
            receipt["why"] += ("; MMC's crash log after this launch: "
                               + " | ".join(receipt["crashlog"]))
        else:
            receipt["why"] = ("MMC's crash log recorded a failure after this launch started: "
                              + " | ".join(receipt["crashlog"]))
    elif not receipt["why"] and receipt["fresh"] is False:
        # No rebuild, no replacement and no crash: MMC reused the staged pack it already had.
        receipt["basis"] = "mmc-reused"
    receipt["verified"] = not receipt["why"]
    return receipt


def _regrown_mods(config, written_ns):
    """`(newer, unstated)` for `config`'s enabled `.fbmod`s against `written_ns`, or `(None, None)`.

    `pack_fingerprint`'s `files` carries every enabled mod's mtime (one entry per copy, so a stale
    root copy cannot hide a live nested one). `newer` are the files written after the applied tree's
    `mods.json` — content replaced under the same name. `unstated` are the ones the config could not
    stat: an older applied tree cannot be shown to be that file's own apply, so it is unproven,
    never assumed unchanged. A config with no `files` at all proves nothing."""
    if not isinstance(config, dict) or not isinstance(config.get("files"), list):
        return None, None
    newer, unstated = [], []
    for item in config["files"]:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            return None, None
        mod, mtime = str(item[0]), item[2]
        if mtime is None:
            unstated.append(mod)
        elif int(mtime) > written_ns + CLOCK_TOLERANCE_NS:
            newer.append(mod)
    return newer, unstated


def _enabled_mod_names(config):
    """The enabled mods of a `pack_fingerprint` answer, in the pack's order, or None when unknown."""
    if not isinstance(config, dict):
        return None
    entries = config.get("entry_list")
    if not isinstance(entries, list):
        return None
    names = []
    for item in entries:
        if not isinstance(item, (list, tuple)) or len(item) < 2 or not item[1]:
            continue
        names.append(str(item[0]))
    return names


def config_fingerprint(receipt):
    """A launch receipt's **config** fingerprint: what MMC was told to apply (M-2584).

    The receipt renamed this from `applied` when `applied` became the applied tree's own receipt
    (`applied_receipt`). A receipt written before that still carries the fingerprint under
    `applied`, and this reads it too, so an old receipt stays attachable."""
    if not isinstance(receipt, dict):
        return None
    newer = receipt.get("config_fingerprint")
    if isinstance(newer, dict):
        return newer
    old = receipt.get("applied")
    if isinstance(old, dict) and "fingerprint" in old:
        return old
    return None


def loaded_record_state(save, path, reader=None):
    """The persisted loaded-franchise record against `save`: clean, stale or a real contradiction.

    The record pins the Madden instance that wrote it (`process`: the PID + start time), and only a
    record that is pinned **and** still matches the running game can contradict the requested save —
    then the pilot would be told to load `save` while `tile` is open, and that is worth refusing.
    A record with no instance in it (an older writer, or one written where the identity could not be
    read) is `stale`: the launch clears it on the way past, so it is recorded, never refused."""
    if path is None:
        return {"path": None, "tile": None, "answer": "none"}
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {"path": str(path), "tile": None, "answer": "none"}
    raw = norm(data.get("tile") or "") if isinstance(data, dict) else ""
    if not raw:
        return {"path": str(path), "tile": None, "answer": "none"}
    wanted = norm(tile_name(save or ""))
    if not wanted or raw == wanted:
        return {"path": str(path), "tile": raw, "answer": "ok" if wanted else "none"}
    pinned = isinstance(data, dict) and bool(data.get("process"))
    active = False
    if pinned:
        try:
            active = bool((reader or navigate_read_loaded)(path))
        except Exception:                     # noqa: BLE001 - unreadable identity is not a refusal
            active = False
    if active:
        return {"path": str(path), "tile": raw, "answer": "contradicts", "save": tile_name(save)}
    return {"path": str(path), "tile": raw, "answer": "stale", "save": tile_name(save),
            "note": "left by an earlier Madden instance; the launch clears it"}


def _probe(value, default):
    """An injected probe (`False`, a callable, a dict) or the live default when it is None."""
    if value is None:
        try:
            return default()
        except Exception:                     # noqa: BLE001 - a failed probe is "unknown"
            return None
    if callable(value):
        try:
            return value()
        except Exception:                     # noqa: BLE001
            return None
    return value


def _default_game_running():
    """Whether Madden27.exe is running, or None when this process may not read the machine."""
    if not machine_evidence():
        return None
    return _madden_running()


def _default_manager_running():
    """Whether MMCModManager.exe is open, or None when this process may not read the machine."""
    if not machine_evidence():
        return None
    return _manager_running()


def machine_preflight(pilot, pack=None, save=None, folder=None, launching=True, enabled=True,
                      ea=None, manager=None, madden=None, packs=None, record=None, offline=None,
                      session=None, helper=None, ea_handoff=True):
    """Check the machine before anything launches, and answer with what each check saw.

    Nine checks, in the order a doomed run fails (M-1843 item 2; `MADDEN_PILOT.md` §5.7):

    * `game` — a drive job (`sim-season`, `advance`) needs `Madden27.exe` running; a launch job
      does not, and records whether it found one (it then only waits for its menu).
    * `ea-client` — `EADesktop.exe` present, with a main window, and whether its own log says
      `criticalOffline`. **This row reports the state and refuses nothing** (D38, JR 2026-11-19):
      the splash dismissal kills the app, so an absent `EADesktop` is expected and MMC's own
      hand-off restarts it (measured 21:02:01, `M-2246`); and a windowless client whose log says
      `criticalOffline` is not proof of a doomed launch either — the same state, eighty seconds
      after `2026-11-19_230214_launch` refused it, reached `MAIN_MENU_RAIL` in 1.37 min with
      `--no-preflight` (M-1917 saw the same at 0.85 min; M-2282). No reading separates healthy
      from stuck reliably (§5.4 keeps its "no pre-run probe" rule), so every state is recorded as
      `ok`/`warn`/`unknown` and the launch's own splash rule and window wait judge the outcome.
    * `ea-session` — the client is **signed in**: the last `DesktopFSM[...]: state changed: X -> Y`
      over the newest `EADesktop*.log` (written in the last 30 min) is `authenticated` or
      `tempOffline`, not `awaitingAuthentication` followed by a `"code":100105` token failure
      (M-2011; corrected by audit-c1 on `4739eadd`, M-2051/M-2064: `has-auth:` is never read,
      because every launch logs `has-auth:[false]` whether the client is signed in or not).
      That client passes `ea-client` and `ea-offline-mode` and still cannot launch — EA sits on
      "Sign in to your EA Account" — so a positive failure refuses with the fix, *open EA Desktop
      and sign in again (password/2FA)*. A missing, stale or state-free log is `unknown`: recorded,
      never refused.
    * `ea-offline-mode` — the client's **offline mode** (JR, 2026-11-18, M-1917): `ea_offline_mode`
      reads EA's own `"offline": true|false` field from the client log, else only an
      `offlineMode`/`isOffline` key in its config (read even when the `Logs` folder is absent;
      a generic `offline` key is not this setting, audit-codex P3). **It no longer refuses** (D38,
      JR 2026-11-19): offline mode is a supported environment, and the splash it used to leave over
      Madden is dismissed once `Madden27.exe` exists — the row reports the state as `warn` and the
      launch proceeds. A negative reading is `ok`; no readable evidence is `unknown` — recorded,
      never refused.
    * `ea-helper` — a leftover `EALaunchHelper.exe` with no Madden running: a helper left past its
      own 60 s watchdog belongs to a launch that never completed. It is **reported**, not refused
      (D38; audit-10 F3): the launch's pre-launch clear ends it after every other refusal has
      passed, and a helper the clear cannot end (an elevated one) is refused there, before the
      start, which is the one case the operator must act on.
    * `mod-manager` — no `MMCModManager.exe` left open: `start` only focuses it, so the pack is
      never applied.
    * `pack` — the requested pack is in the manager's `manager_config.json`, with the `ModData`
      state it is about to touch and whether it writes `Mu Base`.
    * `saves` — the folder the run will use exists, can be listed, and holds the requested save.
    * `loaded-record` — `data/pilot_runs/.loaded_franchise.json` does not name a different
      franchise that the running game actually has open (a stale record is recorded, not refused).

    `ea_handoff=False` is the direct route (`--direct-exe`, §5.4): the game is started itself, not
    handed to EA Desktop, so the four EA rows answer `skipped` instead of judging a client the
    run does not use.

    A check whose evidence cannot be read answers `unknown` and never refuses: a machine that
    cannot run `tasklist`, or a test process, keeps the run's own budgets (the same boundary
    `--launch-grace`/`--launch-stall` keep). `enabled=False` (`--no-preflight`) and a dry run
    return a skipped summary. Returns ``{"ok", "checks", "refusal", "skipped"}``; a refusal is the
    one named cause, in `refusal`."""
    dry = bool(getattr(pilot, "dry_run", False))
    if not enabled:
        return {"ok": True, "skipped": "--no-preflight", "checks": [], "refusal": None,
                "machine": pilot_machine(pilot)}
    if dry:
        return {"ok": True, "skipped": "dry run", "checks": [], "refusal": None,
                "machine": pilot_machine(pilot)}
    folder = Path(folder) if folder else saves_dir()
    checks = []

    def answer(name, verdict, **detail):
        checks.append({"check": name, "answer": verdict, **detail})

    def refuse(why):
        return {"ok": False, "checks": checks, "refusal": why, "machine": pilot_machine(pilot)}

    game = _probe(madden, _default_game_running)
    answer("game", "unknown" if game is None else "ok",
           running=game, process=GAME_PROCESS)
    if not launching and game is False:
        return refuse(
            f"Madden is not running ({GAME_PROCESS}): this job drives the game already on screen "
            f"— launch it first (`launch` / `boot-game`), or pass --franchise on a resumed session")

    if launching and game is not True:
        if not ea_handoff:
            answer("ea-client", "skipped",
                   note="the direct route starts the game itself, not through EA Desktop")
            answer("ea-session", "skipped",
                   note="the direct route starts the game itself, so no EA session is used")
            answer("ea-offline-mode", "skipped",
                   note="the direct route starts the game itself, so EA's offline mode cannot "
                        "cover the run")
            answer("ea-helper", "skipped",
                   note="the direct route starts the game itself, so no EA launch helper hands it over")
        else:
            state = ea if ea is not None else ea_client_state()
            detail = {"process": state.get("process"), "window": state.get("window"),
                      "critical_offline": state.get("critical_offline"), "log": state.get("log")}
            if state.get("process") is False:
                # D38: the splash dismissal kills the app, so an absent EADesktop is expected and
                # MMC's hand-off restarts it (measured 2026-11-19 21:02:01, M-2246). Recorded, not
                # refused; the window wait's own diagnosis names a hand-off that still fails.
                answer("ea-client", "warn", **detail,
                       note="EA Desktop is not running: a dismissed app is expected (D38), and the "
                            "hand-off restarts it; recorded, not refused")
            elif state.get("process") is None or state.get("window") is None:
                answer("ea-client", "unknown", **detail)
            elif state.get("window") == "" and state.get("critical_offline") is True:
                # M-1783's stuck state — and the second live false refusal (M-2282): a windowless
                # `criticalOffline` client launched to MAIN_MENU_RAIL in 1.37 min with
                # `--no-preflight` eighty seconds after `2026-11-19_230214_launch` refused it
                # (M-1917 measured the same at 0.85 min). Under D38 the state is recorded; the
                # splash rule and the window wait decide what the launch does.
                answer("ea-client", "warn", **detail,
                       note="no main window and its own log says criticalOffline: recorded, not "
                            "refused (D38, M-2282) — this state has launched in 1.37 min; the "
                            "splash rule and the window wait judge the launch")
            elif state.get("window") == "":
                answer("ea-client", "warn", **detail,
                       note="no main window, and no log says criticalOffline: recorded, not refused")
            else:
                answer("ea-client", "ok", **detail)

            # The session is the state both checks above miss (M-2011): a client that is online with
            # a window and still cannot answer a GameLaunch, because its refresh token is dead.
            session_info = _probe(session, ea_session_state)
            detail = session_detail(session_info)
            if detail["signed_in"] is None:
                answer("ea-session", "unknown", **detail,
                       note="no readable EA session evidence (missing, stale, state-free or "
                            "still-signing-in log): recorded, not refused")
            elif detail["signed_in"] is False:
                answer("ea-session", "refused", **detail)
                where = f", {detail['file']}" if detail.get("file") else ""
                return refuse(
                    f"EA Desktop is not signed in — {detail.get('reason') or 'its own log says so'}"
                    f"{where}: open EA Desktop and sign in again (password/2FA), then launch "
                    f"again. The client is online and has a window, but EA refuses the hand-off "
                    f"while it sits on the sign-in screen, so no Madden window can appear")
            else:
                answer("ea-session", "ok", **detail)

            # Offline mode is a supported environment (D38, JR 2026-11-19): the splash it used to
            # leave over Madden is dismissed once `Madden27.exe` exists, so the row reports the
            # state and the launch proceeds. No readable evidence is a pass, never a false refusal.
            offline_info = _probe(offline, ea_offline_mode)
            detail = offline_detail(offline_info)
            if offline_info is None:
                answer("ea-offline-mode", "unknown", **detail,
                       note="no readable offline-mode evidence: recorded, not refused")
            elif detail["offline_mode"]:
                answer("ea-offline-mode", "warn", **detail,
                       note="offline mode is supported (D38): recorded, and the splash is "
                            "dismissed once Madden27.exe exists — not refused")
            else:
                answer("ea-offline-mode", "ok", **detail)

            # Same failure family, other half (M-2011): the previous launch's helper still running.
            # It is reported here, not refused (audit-10 F3): the pre-launch clear in `_start_madden`
            # ends it after every other refusal has passed, and a helper it cannot end is refused
            # there, before the start.
            helper_state = _probe(helper, ea_helper_state)
            if not isinstance(helper_state, dict):
                helper_state = {"running": None, "madden": None}
            detail = {"running": helper_state.get("running"), "madden": helper_state.get("madden"),
                      "process": EA_HELPER, "watchdog_s": EA_HELPER_WATCHDOG_S}
            if helper_state.get("running") is None:
                answer("ea-helper", "unknown", **detail)
            elif helper_state.get("running") and helper_state.get("madden") is not True:
                answer("ea-helper", "warn", **detail,
                       note="a stale launch helper will be cleared before the start; if the clear "
                            "cannot end it (an elevated one), the launch refuses there")
            elif helper_state.get("running"):
                answer("ea-helper", "warn", **detail,
                       note="a launch helper is running beside Madden: a launch is in progress, "
                            "recorded, not refused")
            else:
                answer("ea-helper", "ok", **detail)

        open_manager = _probe(manager, _default_manager_running)
        answer("mod-manager", "unknown" if open_manager is None else "ok",
               running=open_manager, process=MANAGER_EXE)
        if open_manager:
            return refuse(MANAGER_OPEN_WHY)

        state = pack_state(pack) if packs is None else packs
        if pack:
            detail = dict(state or {"pack": pack, "present": None})
            if state is None:
                answer("pack", "unknown", pack=pack)
            elif not state.get("present"):
                answer("pack", "refused", **detail)
                return refuse(
                    f"the pack {pack!r} is not in the Mod Manager's config "
                    f"({state.get('config') or 'manager_config.json'}): `-launch` would apply "
                    f"nothing and no window would appear — add it to the pack list, or ask for one "
                    f"of {', '.join(state.get('packs') or []) or 'the packs it holds'}")
            else:
                answer("pack", "ok", **detail)

    exists = folder.is_dir()
    readable = exists and _can_list(folder)
    if not exists and machine_evidence():
        answer("saves", "refused", folder=str(folder), exists=False)
        return refuse(
            f"the saves folder {folder} does not exist: MADDEN_SAVES_DIR (or the default) names "
            f"the folder Madden reads, and no save can be listed from it — point it at the saves "
            f"folder Madden uses")
    if exists and not readable:
        answer("saves", "refused", folder=str(folder), exists=True, readable=False)
        return refuse(f"the saves folder {folder} cannot be listed: check its permissions")
    entry = {"check": "saves", "folder": str(folder), "exists": exists, "readable": readable,
             "env": os.environ.get("MADDEN_SAVES_DIR") or None,
             "answer": "ok" if exists else "unknown"}
    if save:
        save_path = folder / str(save)
        entry["save"] = str(save)
        entry["present"] = save_path.is_file() if exists else None
        if exists and not save_path.is_file():
            entry["answer"] = "refused"
            checks.append(entry)
            return refuse(f"no save {save} in {folder} (clone-save first)")
    checks.append(entry)

    recorded = (record if record is not None
                else loaded_record_state(save, getattr(pilot, "loaded_state_path", None)))
    if recorded.get("answer") == "contradicts":
        answer("loaded-record", "refused", **recorded)
        return refuse(
            f"{tile_name(save)} was asked for but the running game has "
            f"{recorded.get('tile')!r} open ({recorded.get('path')}): quit that franchise first, or "
            f"boot {recorded.get('tile')!r} instead")
    answer("loaded-record", recorded.get("answer") or "none", **recorded)
    return {"ok": True, "checks": checks, "refusal": None, "skipped": None,
            "machine": pilot_machine(pilot)}


def _can_list(folder):
    """Whether `folder` can be listed: an unreadable saves folder is a named refusal, not a wait."""
    try:
        with os.scandir(folder):
            return True
    except OSError:
        return False


def _preflight_refusal(summary, **extra):
    """`_refuse` for a preflight that said no, carrying every check's answer on the refusal."""
    return _refuse(summary.get("refusal") or "preflight refused the run", preflight=summary, **extra)


def launch_data_path(pack):
    """The `-dataPath` a launch of `pack` must carry: `ModData\\<pack>`, as MMC writes it."""
    return f"ModData\\{pack}"


def norm_data_path(value):
    """One comparable form of a `-dataPath`: backslashes, no doubled separator, no `.` segment, no
    trailing separator, case-folded.

    Every separator is folded to a single `\\` and a `.` segment is dropped, so `ModData\\Mu Tune`,
    `ModData\\.\\Mu Tune` and `./ModData/Mu Tune/` are one path (audit-cp M-2986 L3). A `..`
    segment is **kept as written**, never resolved: a path that climbs out of a tree is not that
    tree, so `ModData\\Mu Tune\\..\\Mu Test` still fails the comparison (fail-closed) instead of
    normalising onto a pack it may not be reading."""
    text = str(value or "").strip().strip('"').strip("'").replace("/", "\\")
    text = re.sub(r"\\{2,}", "\\\\", text)
    parts = [part for part in text.split("\\") if part not in ("", ".")]
    return "\\".join(parts).casefold()


def install_dir(moddata=None, machine=None):
    """The game's install folder that holds `datapath`/`datapath.old`, or None when unreadable here.

    The live file sits beside `Madden27.exe`, one level above the `ModData` root (M-3001). The root
    is the same one the applied-tree receipt reads: `moddata` when given, else `MU_MODDATA_DIR`, else
    the pilot's measured install — and a process that may not judge the machine (pytest) reads
    nothing, the same rule `applied_tree_root` follows, so the suite never touches JR's PC."""
    if moddata is not None:
        return Path(moddata).parent
    if os.environ.get(MODDATA_DIR_ENV):
        return moddata_dir().parent
    evidence = machine_evidence() if machine is None else machine
    return moddata_dir().parent if evidence else None


def _names_pack(value, pack):
    """Whether a `-dataPath`/`datapath` value names `ModData\\<pack>` (case-insensitive, whole)."""
    text = norm_data_path(value)
    wanted = norm_data_path(launch_data_path(pack))
    return text == wanted or text.endswith("\\" + wanted)


def data_path_provenance(pack, identity, *, datapath_file=None, datapath_old_file=None,
                         require_fresh=True, allow_file_without_identity=False):
    """The running game's data path against the pack this launch asked for.

    Returns `(expected, actual, verified, why, source)`, where `expected` is `ModData\\<pack>`,
    `source` is `"command_line"`, `"datapath_file"`, `"datapath_old"` or `"none"`, and `verified` is

    * **True** when the command line carries that path (case-insensitive; `/` and `\\` alike),
      either as MMC writes it (`ModData\\<pack>`) or as an absolute path whose own tail is that, or
      — when the command line carries **no** `-dataPath` — when the game **consumed** MMC's
      `<install>\\datapath` record: that file is **gone** and its renamed twin `<install>\\datapath.old`
      is present, names the pack, and is this launch's file (see below);
    * **False** when the command line was read and carries another pack's `-dataPath` (a
      contradiction, even when the records agree), or names none and the records cannot prove
      consumption:
      - `<install>\\datapath` is still **present** — MMC wrote it but `Madden27.exe`/`dpapi.dll`
        never renamed it to `datapath.old`, so the game did not read the pack and may be running
        vanilla (audit-cp M-3037, from M-3036's four retracted runs). A present `datapath`
        fails whether or not a `datapath.old` also exists;
      - `datapath.old` is absent, unreadable or empty (nothing was consumed);
      - `datapath.old` names another pack;
      - `datapath.old` was written **after** the running process's own `started`
        (+ `CLOCK_TOLERANCE_NS`, audit-cp M-3011 MED-1) — the game reads the record as it starts, so
        a later write cannot be what it read;
      - with `require_fresh`, `datapath.old` is older than this launch started (a stale record of an
        earlier launch);
    * **None** when the identity or its command line could not be read (no identity, or
      PowerShell's `Get-Process` fallback with no command line). Windows, EA's anti-cheat or a
      protected process can hide it, and an unproven provenance must not turn a launch the applied
      tree already vouches for into a failure. **On a fresh launch the files are still evidence**
      (JR 2026-11-29, M-3052/M-3055): with `allow_file_without_identity`, an unreadable identity or
      command line falls through to the same consumed-record check instead of answering None at
      once — the record's own after-start bound still applies whenever the identity carries a
      readable `started`. A readable command line with the wrong `-dataPath` still fails closed. A
      reused tree (`mmc-reused`) or an `already-running` game passes the default False, because
      there the receipt describes a process this run did not start.

    `datapath_file` is `read_datapath_file`'s answer for `<install>\\datapath` and
    `datapath_old_file` its answer for `<install>\\datapath.old`; the combined dict
    `read_datapath_files` returns is accepted as `datapath_file` too, so one read can be passed
    whole.

    `require_fresh` is False for a tree MMC **reused** (`basis: "mmc-reused"`): that launch applies
    nothing, so its `datapath.old` may be older than the launch start, while it must still name the
    pack. **Either way** a record whose `mtime_ns` is later than the running process's own `started`
    (plus `CLOCK_TOLERANCE_NS`) is refused (audit-cp M-3011 MED-1): the game renamed the file as it
    started, so a file written after an already-running game started cannot prove what that game
    read. `why` is the sentence for a False, else None."""
    expected = launch_data_path(pack)
    identity = identity if isinstance(identity, dict) else None
    actual = identity.get("data_path") if identity else None
    if (identity is None or identity.get("command_line") is None) and not allow_file_without_identity:
        return expected, actual, None, None, "none"
    if datapath_old_file is None and isinstance(datapath_file, dict):
        # `read_datapath_files`' combined answer: both records under their own names.
        if DATAPATH_FILE in datapath_file or DATAPATH_OLD in datapath_file:
            combined = datapath_file
            datapath_file = combined.get(DATAPATH_FILE)
            datapath_old_file = combined.get(DATAPATH_OLD)
    if actual is not None:
        # The CLI's own `-dataPath` is an accepted source, and a contradictory one fails closed even
        # when the records agree: the game was handed another pack on its command line.
        if _names_pack(actual, pack):
            return expected, actual, True, None, "command_line"
        why = f'Madden27.exe launched with -dataPath "{actual}", not the expected "{expected}"'
        return expected, actual, False, why, "command_line"
    # No `-dataPath` on the command line: the real PC-1 MMC v1.1.0.7 + EA AntiCheat case
    # (`command_line` is literally `"Madden27.exe"`). MMC writes `<install>\datapath`, and the game
    # consumes it by renaming it to `datapath.old` (audit-cp M-3037).
    live = datapath_file if isinstance(datapath_file, dict) else {}
    old = datapath_old_file if isinstance(datapath_old_file, dict) else {}
    if live.get("present"):
        text = live.get("text")
        why = (f'MMC wrote the datapath file {(live.get("path") or "datapath")}'
               f'{f" naming \"{text}\"" if text else ""} but Madden27.exe did not consume it: '
               f'it was not renamed to {DATAPATH_OLD} by dpapi.dll, so the running game never read '
               f'"{expected}" and may be running vanilla')
        return expected, text, False, why, "datapath_file"
    if not old.get("present") or not old.get("text"):
        where = old.get("path") if old.get("path") else f"{DATAPATH_OLD} beside the exe"
        why = (f'Madden27.exe launched without the expected -dataPath "{expected}": its command '
               f'line carries none, no {DATAPATH_FILE} was consumed (it is absent) and '
               f'{where} is missing or unreadable, so the game may be reading the vanilla data path')
        return expected, None, False, why, "none"
    text = old.get("text")
    if not _names_pack(text, pack):
        why = (f'the consumed datapath record {(old.get("path") or DATAPATH_OLD)} names "{text}", '
               f'not the expected "{expected}"')
        return expected, text, False, why, "datapath_old"
    # A record written **after** the running game started cannot be the one it renamed and read
    # (audit-cp M-3011 MED-1). This holds on every basis, `mmc-reused` included: there the record may
    # predate the launch, but it still may not postdate the process.
    started = identity.get("started") if isinstance(identity, dict) else None
    mtime_ns = old.get("mtime_ns")
    if started is not None and mtime_ns is not None:
        try:
            started_ns = int(float(started) * 1_000_000_000)
        except (TypeError, ValueError, OverflowError):
            started_ns = None
        if started_ns is not None and int(mtime_ns) > started_ns + CLOCK_TOLERANCE_NS:
            written_at = datetime.datetime.fromtimestamp(int(mtime_ns) / 1e9).isoformat(timespec="seconds")
            started_at = datetime.datetime.fromtimestamp(started_ns / 1e9).isoformat(timespec="seconds")
            why = (f'the consumed datapath record {(old.get("path") or DATAPATH_OLD)} was written at '
                   f'{written_at}, after Madden27.exe started at {started_at}, so the running game '
                   f'never read it')
            return expected, text, False, why, "datapath_old"
    if require_fresh and old.get("fresh") is not True:
        fresh = old.get("fresh")
        age = "older than this launch start" if fresh is False else "of unreadable age"
        why = (f'the consumed datapath record {(old.get("path") or DATAPATH_OLD)} is stale ({age}), '
               f'so it may be an earlier pack\'s record rather than this launch\'s')
        return expected, text, False, why, "datapath_old"
    return expected, text, True, None, "datapath_old"


def landing_screen_signal(screen, frame=None):
    """The launch landing's own modded/vanilla signal (audit-cp M-3037).

    `"modded"` for the screens a one-mode Franchise menu opens on (`FRANCHISE_LANDING`,
    `FRANCHISE_LIST`) or a loaded franchise's hub (`HUBS`); `"vanilla"` for the unmodified main menu
    (`MAIN_MENU`, `MAIN_MENU_RAIL`); `"other"` for a screen that is neither, and `None` when the
    launch recorded no screen at all. It is the second signal beside the datapath consumption proof:
    a pack whose launch never reaches the Franchise UI did not load into the UI (M-3036).

    `frame` is the landing look the launch took. It is accepted so a receipt can be replayed through
    this call unchanged, but it is deliberately **not** used as a discriminator (M-3067 HIGH-1): the
    recheck of `ca97991c` showed `AUTHENTIC`, `PERSONA ENGINE`, `ONLINE LEAGUES` and `TEAM PASS` are
    on the real modded landing's own header and tagline too (579 of 587 corpus landings), and no
    vanilla frame classified as `FRANCHISE_LANDING` has been captured yet. The catalog screen alone
    decides, and the consumed `datapath` record is the real proof of what the game read."""
    if screen is None:
        return None
    if screen in LANDING_MODDED_SCREENS:
        return "modded"
    if screen in LANDING_VANILLA_SCREENS:
        return "vanilla"
    return "other"


def franchise_only_mod(config=None, applied=None):
    """Whether the pack enables a `Mu_FranchiseOnly*` mod: True, False, or None when unknown.

    Read from the config fingerprint's `entry_list` (what MMC was told to apply) and, when that is
    unreadable, from the applied tree's own `mods` (what MMC says it loaded). A pack that enables it
    has no ULTIMATE TEAM rail, so its landing screen is probative: landing on `MAIN_MENU_RAIL`
    means the mod did not reach the UI (audit-cp M-3037). Both sources unreadable is None —
    unknown, not a negative."""
    names = []
    for entry in ((config or {}).get("entry_list") or []) if isinstance(config, dict) else []:
        if isinstance(entry, (list, tuple)) and len(entry) >= 2 and entry[1]:
            names.append(str(entry[0]))
    if not names and isinstance(applied, dict):
        for entry in applied.get("mods") or []:
            if isinstance(entry, dict) and entry.get("file_name"):
                names.append(str(entry["file_name"]))
    if not names:
        return None
    return any(Path(name).name.casefold().startswith(FRANCHISE_ONLY_MOD) for name in names)


@job("launch")
def launch(pilot, pack=DEFAULT_PACK, run=None, madden_running=None, timeout=LAUNCH_TIMEOUT, progress=None,
           manager_running=None, process_identity=None, fingerprint=None, folder=None, watcher=None,
           launch_grace=MANAGER_EXIT_GRACE, launch_stall=LAUNCH_STALL, load_stall=LOAD_STALL,
           preflight=True, preflight_state=None, direct_exe=None, packs=None, keep_splash=False,
           install=None):
    """Start Madden through the MMC Mod Manager with `pack` (unless Madden already runs), wait
    for its window, then press through the cold boot (ACCOUNT ERROR, splash, title) to a menu:
    the vanilla main menu, the Franchise panel a one-mode menu such as Mu Franchise Only opens
    on (FRANCHISE_LANDING), CURRENT FRANCHISES on a warm start, or a hub. A screen that stays
    unrecognised stops as Unknown with its screenshot.

    The manager runs with its own folder as the working directory (launch_cwd), and the job
    refuses while another MMCModManager.exe is open: `start` would only focus that window, so the
    pack would never be applied and the run would wait 300 s for nothing.

    It is also a saves-folder job for start-up recovery (M-1098): Madden reads that folder the
    moment it starts, so an unrestored park from a crashed run is put back — or the launch is
    refused with the exact `restore-saves` command — before the manager runs at all (audit
    M-1164 F2). The flag is not involved: the check runs whether or not a park was asked for.

    `timeout` is a whole number of seconds, at least `LAUNCH_MIN_TIMEOUT`, and it is **one budget**
    for the window wait and the menu wait together; anything else is refused before the saves
    folder, the manager or a key is touched (audit-h5 F2: `nan`/`inf` crashed in `patience()` and a
    non-positive number started Madden and then gave up on its first poll).

    `launch_grace` (`--launch-grace`, default `MANAGER_EXIT_GRACE`) is how long the window wait
    keeps going after MMCModManager.exe has been seen running and has exited: the manager hands
    the launch to EA Desktop, so a manager that is gone with no window means EA dropped it, and
    the job stops then — naming the EA client, with EA's own log tail in `launch_diagnosis`
    (M-1783) — instead of waiting out the rest of `--timeout`.

    `launch_stall` (`--launch-stall`, default `LAUNCH_STALL`) is the manager-alive counterpart
    (M-1838): a manager that is running but writing nothing for that long is waiting on its own
    prompt (most often the elevated symlink step), and the job stops naming what to approve rather
    than sitting in `cmd.exe /c start` for the whole launch budget.

    `load_stall` (`--load-stall`, default `LOAD_STALL`) is the other early hand-back (M-1865
    Scope C): once the window is up, a pre-menu frame that stays identical for that long is a load
    that is not progressing, and the job stops naming the screen instead of spending the rest of
    `--timeout` on it. `preflight` (`--no-preflight` turns it off) is the machine check that runs
    before anything starts (M-1843): EA Desktop, a leftover Mod Manager, the saves folder, the
    loaded-franchise record and the requested pack, each answered in `result["preflight"]`.

    `direct_exe` (`--direct-exe`, opt-in; M-1987) starts the game's own exe after MMC has applied
    the pack once, instead of `MMCModManager -launch`, so there is no `EALauncher`/RTP hand-off and
    no EA hand-off for the preflight to judge (`ea_handoff=False` for its four EA rows). The route
    proves the apply before a key or a start — the manager holds the pack, `ModData/<pack>` under the
    exe's own install holds files, and `datapath.old` names that same pack — and refuses when any
    of it is missing, unreadable or names another pack, under `--no-preflight` too. The receipt
    always says which route ran: `launch_route` is `"direct-exe"` or `"mmc"`, with `launch_caps`
    beside it even on a refusal.

    **`applied_verified` is the applied tree's own receipt, not the config's name** (M-2584): the
    receipt carries `config_fingerprint` (what MMC was told to apply, `pack_fingerprint`) beside
    `applied` (`applied_receipt`: `ModData/<pack>/Data/mods.json`, every enabled mod in the pack's
    order with a version, no mod the pack does not enable, newer than this launch's start — or the
    staged pack MMC **reused**, recorded `fresh: false` / `basis: "mmc-reused"` — and no MMC
    crashlog line written after it). A refused, cancelled or skipped apply — M-2582's `Mu Test` at
    16:48 — now reads `applied_verified: false` with the reason, so no receipt can claim a pack
    the game never loaded.

    **The receipt also proves the launch's own data path** (`data_path_expected`,
    `data_path_actual`, `data_path_verified`, `data_path_source`, `data_path_file`,
    `data_path_old_file`, `data_path_read_ns`): MMC starts `Madden27.exe -dataPath "ModData\\<pack>"`
    on PC-2, while MMC v1.1.0.7 + EA AntiCheat on PC-1 starts a plain `"Madden27.exe"` and writes
    `<install>\\datapath` instead (live read, M-3001). The command line is compared with
    `ModData\\<pack>` case-insensitively (`/` and `\\` alike, and an absolute path whose own tail is
    that argument). When it carries no `-dataPath` at all, `Madden27.exe`'s `dpapi.dll` **consumes**
    the record by renaming it to `datapath.old`, so a verified launch has `datapath` **absent** and a
    `datapath.old` that names the pack **and** is this launch's (its mtime is MMC's write time, so
    within the 2 s clock tolerance of the start unless MMC reused the tree, and never later than the
    process's own start). The read is taken **after the menu wait** — a stable screen — not at
    process start, because the rename happens during the load, and `data_path_read_ns` records when
    it ran. A still-present `datapath` is `data_path_verified: false` — MMC wrote it but the game
    never read it, so the run may be vanilla (audit-cp M-3037, from M-3036's four retracted runs) —
    and so is an absent/unreadable/stale/wrong-pack `datapath.old`; `data_path_source` says which
    answered (`command_line`, `datapath_old`, `datapath_file` for the unconsumed live file, or
    `none`). Any of those False fails `applied.verified` with `applied.reason`/`applied.why`. A
    command line that could not be read (anti-cheat, a protected process) still falls through to the
    consumed-record check on a **fresh** launch (JR 2026-11-29, M-3052/M-3055): the files prove the
    pack, with the after-start bound whenever `started` is readable, and `data_path_verified` is
    None only when neither read exists (a reused `mmc-reused` tree or an `already-running` game,
    where this run did not start the process). `data_path_note` explains the one by-design False,
    the `--direct-exe` route, which starts the exe itself and proves the pack with
    `datapath`/`datapath.old` and the tree (`direct_state`).

    **The landing screen is the second signal** (`landing_screen`, `landing_screen_name`,
    `landing_franchise_mod`, `landing_note`; audit-cp M-3037): `landing_screen` is `"modded"` for
    `FRANCHISE_LANDING`/`FRANCHISE_LIST`/a hub, `"vanilla"` for `MAIN_MENU`/`MAIN_MENU_RAIL`, else
    `"other"`/None, and `landing_screen_name` is the catalog screen itself. A `FRANCHISE_LANDING`
    classification is ambiguous — the vanilla main menu draws the Franchise cards behind its rail —
    but the landing's OCR words cannot tell the two apart: the real modded landing carries
    `AUTHENTIC`/`PERSONA ENGINE`/`ONLINE LEAGUES`/`TEAM PASS` in its own header and tagline
    (M-3067 HIGH-1), so the catalog screen alone decides and the datapath consumption proof is the
    real evidence of what loaded. When the config or the applied tree enables a `Mu_FranchiseOnly*`
    mod and the launch (other than `--direct-exe`) lands on `MAIN_MENU`/`MAIN_MENU_RAIL`, the mod
    did not reach the UI and `applied.verified` fails with `landing_note` naming the screen and the
    expected `FRANCHISE_LANDING` (M-3036).

    **The start route is recorded too** (`launch_start`: `task:<name>`, `cmd-start`, `seat-agent`,
    `direct-exe` or `already-running`; M-3037), so a receipt and the tuning gate can say how the
    game was started — the route M-3036 measured apart.

    **The EA splash is dismissed after every refusal has passed** (JR 2026-11-19; audit-10 F3): the
    pre-launch clear runs in `_start_madden`, after this preflight and the manager-open check, so a
    run that refuses anyway kills nothing; the splash holders (`SPLASH_HOLDERS`) are then killed on
    the first poll of the window wait that sees `Madden27.exe`, and `result["splash"]` records what
    was found, what was ended and what was left alive. It never fails a launch — nothing to kill, an
    unreadable process list and a refused (elevated) kill are all recorded and the run continues; a
    stale helper the clear could not end is the one refusal, and it comes before the start.
    `--keep-splash` suppresses the kill for a run that wants the splash left in place. Read and kill
    go through the run's driver, so a `--dry-run` sends neither (audit-10 F1)."""
    folder = Path(folder) if folder else saves_dir()
    try:
        timeout = int(timeout)
    except (TypeError, ValueError, OverflowError):
        return _refuse(f"--timeout must be a whole number of seconds, not {timeout!r}", pack=pack)
    if timeout < LAUNCH_MIN_TIMEOUT:
        return _refuse(f"--timeout {timeout}s is too short to start Madden "
                       f"({LAUNCH_MIN_TIMEOUT} s minimum)", pack=pack)
    launch_grace, why = _launch_grace(launch_grace)
    if why:
        return _refuse(why, pack=pack)
    launch_stall, why = _launch_stall(launch_stall)
    if why:
        return _refuse(why, pack=pack)
    load_stall, why = _load_stall(load_stall)
    if why:
        return _refuse(why, pack=pack)
    # Start-up recovery first (audit A1 MED-1, the same order `sim-season` and `advance` use): a
    # crashed run's park is put back before the preflight judges the saves folder. `launch` passes
    # no save, so its own `saves` check cannot trip on a parked file, but the order must not depend
    # on that: one rule for every saves-folder job.
    recovered, park_why = recover_park(folder, watch=watcher, dry_run=getattr(pilot, "dry_run", False))
    if park_why:
        return _refuse(park_why, park_recovery=recovered)
    # The pre-launch splash clear is NOT here (audit-10 F3): it runs in `_start_madden`, after this
    # preflight and after the manager-open check, so a run that refuses anyway kills nothing.
    # The preflight (M-1843): a doomed launch is named here in seconds, before the saves folder is
    # touched, the manager started or a key pressed. `--no-preflight` skips it; a dry run always does.
    checked = machine_preflight(pilot, pack=pack, folder=folder, launching=True, enabled=preflight,
                                ea_handoff=direct_exe is None, **(preflight_state or {}))
    progress.update(preflight=checked)
    if not checked.get("ok"):
        # A refusal before `_start_madden` still records the requested route and its caps, so a
        # refused direct start is never read as an MMC one (audit-codex P2, M-1995); `splash` rides
        # on every refusal after a clear (audit-10 F4).
        route, caps = _launch_receipt(direct_exe, timeout, launch_grace, launch_stall, load_stall)
        return _preflight_refusal(checked, pack=pack, launch_route=route, launch_caps=caps,
                                  launch_start=None,
                                  direct_exe=None if direct_exe is None else str(direct_exe),
                                  splash=progress.get("splash"))
    # The launch start: the applied tree's `mods.json` must be at least this new to be this launch's
    # own work (M-2584). Taken before the start so a manager that writes during the apply is inside
    # the bound, and a tree left from an earlier launch is not.
    launch_started = time.time_ns()
    screen, argv, refusal = _start_madden(pilot, pack, run, madden_running, manager_running, timeout, progress,
                                          launch_grace=launch_grace, launch_stall=launch_stall,
                                          load_stall=load_stall, direct_exe=direct_exe, packs=packs,
                                          keep_splash=keep_splash)
    if refusal:
        return _refuse(refusal, **progress)
    # Provenance for a later same-process fixture (F6): the Windows PID + start time make the
    # instance identifiable, and the applied pack's state makes it checkable. The config fingerprint
    # says what MMC was told to apply; the applied tree's own receipt says whether it did (M-2584).
    # A machine that cannot read either records it as unverified; that is not a launch failure,
    # it just makes this receipt unusable for attachment.
    try:
        from pipeline.gpu_queue import process_check
        identity = (process_identity or process_check.madden_process_identity)()
    except Exception:                        # noqa: BLE001 - record provenance, never guess it
        identity = None
    try:
        from pipeline import mod_packs
        config = (fingerprint or mod_packs.pack_fingerprint)(pack)
    except Exception:                        # noqa: BLE001
        config = None
    identity = identity if isinstance(identity, dict) else None
    # The applied tree must be MMC's own work for **this** launch, so it has to be newer than the
    # start. The direct route applies nothing itself (it starts an exe on a pack somebody applied),
    # so it is checked without the freshness bound and says so in `basis` (M-2584).
    basis = "direct-exe" if direct_exe is not None else "mmc"
    applied = applied_receipt(pack, config=config if isinstance(config, dict) else None,
                              since=None if basis == "direct-exe" else launch_started)
    # `applied_receipt` names its own exception to the route: "mmc-reused" for a staged pack MMC
    # reused instead of rebuilding (audit-c1 F1 on M-2588). The route is the fallback.
    applied["basis"] = applied.get("basis") or basis
    # The launch's own data path: MMC v1.1.0.7 passes no `-dataPath` and writes `<install>\datapath`
    # instead (M-3001), which Madden27.exe's dpapi.dll consumes by renaming it to `datapath.old`.
    # Reading both is the consumption proof (audit-cp M-3037): a still-present `datapath` means the
    # game did not read it. A tree MMC reused was not applied by this launch, so its record may
    # predate the start (M-3002).
    where = install if install is not None else install_dir()
    # Read **after** the menu wait (the stable screen), not at process start: `dpapi.dll` renames the
    # record during the load, so a read taken before the game is up could see the not-yet-consumed
    # file (audit-cp M-3048). The read time rides the receipt so a recheck can order it against the
    # launch start and the consumed record's mtime.
    data_path_read_ns = time.time_ns()
    datapath_files = read_datapath_files(where, since=launch_started)
    datapath_file = datapath_files[DATAPATH_FILE]
    datapath_old_file = datapath_files[DATAPATH_OLD]
    data_path_expected, data_path_actual, data_path_verified, data_path_why, data_path_source = \
        data_path_provenance(pack, identity, datapath_file=datapath_file,
                             datapath_old_file=datapath_old_file,
                             require_fresh=applied.get("basis") != "mmc-reused",
                             # JR's ruling (2026-11-29, M-3052/M-3055): on a fresh launch the game's
                             # own consumed record proves the pack even when the command line is
                             # unreadable (`iter 0`'s `process: null`). A reused tree or an already
                             # running game keeps the old None — the receipt describes a process this
                             # run did not start, so no file can prove what it read.
                             allow_file_without_identity=(not progress.get("already_running")
                                                          and applied.get("basis") != "mmc-reused"))
    data_path_note = None
    if data_path_verified is False:
        if basis == "direct-exe":
            # This route starts the exe itself with no arguments; its proof of the applied pack is
            # `direct_state` (the manager config, a nonempty ModData tree and `datapath`/`datapath.old`
            # naming the pack), taken before the start. The measured line is recorded, not used to
            # refuse.
            data_path_note = (
                "direct-exe: this route starts Madden27.exe itself with no -dataPath and proves "
                "the applied pack with datapath (or datapath.old) and the tree (direct_state), so a "
                "missing -dataPath is expected here and does not fail applied_verified")
        else:
            applied["verified"] = False
            applied["reason"] = data_path_why
            applied["why"] = (f"{applied['why']}; {data_path_why}" if applied.get("why")
                              else data_path_why)
    # The landing screen is the second signal (audit-cp M-3037): a launch whose pack enables a
    # Mu_FranchiseOnly* mod opens FRANCHISE_LANDING, so landing on MAIN_MENU/MAIN_MENU_RAIL means the
    # mod did not load into the UI even when MMC applied it (M-3036: all four retracted runs landed on
    # MAIN_MENU_RAIL). Recorded on every launch; it fails `applied_verified` only when the pack
    # enables that mod and this is not the direct route (which proves its own apply before starting).
    # The landing's OCR words are not a discriminator: the real modded landing carries the same
    # AUTHENTIC / PERSONA ENGINE / ONLINE LEAGUES / TEAM PASS strip (M-3067 HIGH-1).
    landing = landing_screen_signal(screen)
    franchise_mod = franchise_only_mod(config, applied)
    landing_note = None
    if landing == "vanilla" and franchise_mod is True and basis != "direct-exe":
        landing_note = (f"the launch landed on {screen} (the vanilla main menu) although the pack "
                        f"enables a Mu_FranchiseOnly* mod, so the mod did not load into the UI "
                        f"(expected FRANCHISE_LANDING)")
        applied["verified"] = False
        applied["reason"] = landing_note
        applied["why"] = (f"{applied['why']}; {landing_note}" if applied.get("why")
                          else landing_note)
    return {"status": "ok", "pack": pack, "command": argv, "already_running": progress.get("already_running"),
            "screen": screen, "cwd": progress.get("cwd"),
            "launch_route": progress.get("launch_route"), "launch_caps": progress.get("launch_caps"),
            "launch_start": progress.get("launch_start"),
            "direct_exe": progress.get("direct_exe"), "direct_state": progress.get("direct_state"),
            "process": identity, "process_verified": bool(identity),
            "data_path_expected": data_path_expected, "data_path_actual": data_path_actual,
            "data_path_verified": data_path_verified, "data_path_source": data_path_source,
            "data_path_file": datapath_file, "data_path_old_file": datapath_old_file,
            "data_path_read_ns": data_path_read_ns, "data_path_note": data_path_note,
            "landing_screen": landing, "landing_screen_name": screen,
            "landing_franchise_mod": franchise_mod, "landing_note": landing_note,
            "config_fingerprint": config, "applied": applied,
            "applied_verified": bool(applied.get("verified")),
            "splash": progress.get("splash"),
            "park_recovery": recovered, "preflight": checked}


def _default_launch_runner(pack):
    """Return the default callable that starts MMC Mod Manager for `pack` (Seat 2 or local).

    **Seat 1 starts the launch detached** (audit A1 HIGH-1). `cmd.exe /c start "<MMC>" -launch
    <pack>` is a WSL interop call, and WSL waits on the whole descendant process tree: with MMC
    blocked on an unapproved elevation (M-1838) the old `subprocess.run(argv, check=True)` sat
    inside that call for 20 minutes, so nothing downstream ever ran — not `_wait_window`, not
    `--launch-stall`, not `--launch-grace`, not `--launch-timeout`. The start is now handed to a
    detached child (own session, stdin/stdout/stderr dropped) and this call returns; the window
    wait owns the budget, and `_start_madden` runs even this short wait off the calling thread.

    A start that cannot happen at all still reads as the refusal it always did: `Popen` raises
    `FileNotFoundError` for a missing `cmd.exe`, and a command line that exits at once with a
    non-zero code is a `CalledProcessError` — both are caught by `_start_madden` inside
    `LAUNCH_SETTLE`, because a bad command fails in milliseconds. A child still alive after
    that is a launch in progress, not a failure.
    """
    if win.seat_url() is not None:
        exe_win = win.to_windows_path(os.path.join(manager_dir(), MANAGER_EXE))
        return lambda _argv: win.call(["run", "--exe", exe_win, "--args", "-launch", pack])

    def start(argv):
        proc = subprocess.Popen(argv, cwd=launch_cwd(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        try:
            code = proc.wait(timeout=LAUNCH_SETTLE)
        except subprocess.TimeoutExpired:
            return                       # alive and working: the caps judge the launch from here
        if code:
            raise subprocess.CalledProcessError(code, argv)
    return start


def _windows_form(path):
    """A WSL path (`/mnt/c/...`) in Windows form (`C:\\...`); anything else is returned unchanged.

    The mirror of `_wsl_form`, kept string-only so building the direct route's command needs no
    `wslpath` call (the same reason `launch_command` converts the manager's path itself)."""
    m = re.match(r"^/mnt/([a-zA-Z])(/.*)?$", str(path))
    if m:
        return f"{m.group(1).upper()}:" + (m.group(2) or "/").replace("/", "\\")
    return str(path)


def local_path(path):
    """The one canonical **local** (WSL) path for a supplied Windows or WSL path, absolute.

    Every seat starts the game through WSL interop, so a Windows-form argument (`C:\\Games\\…`,
    which the runbook advertises) has to be mapped to `/mnt/c/Games/…` before anything stats it,
    reads beside it or hands it to a Linux `Popen`, and a relative argument has to be made
    absolute before the start command is built, because the child runs inside the game's own
    folder (audit-codex P2, M-1995). An empty argument stays empty."""
    text = str(path or "")
    if not text:
        return ""
    return os.path.abspath(_wsl_form(text))


def direct_exe_command(exe):
    """How the direct route starts the game: `cmd.exe /c start "" "<Madden27.exe>"`, nothing else.

    No Mod Manager and no `EALauncher`/RTP hand-off — the possible route round EA Desktop's
    offline-mode splash (M-1987). The pack the game loads is whatever MMC applied last, which is
    why the route refuses unless that applied state is proven (`direct_exe_state`). The exe is
    absolute and in Windows form: the child is started with the game's folder as its working
    directory, so a relative argument would resolve inside that folder and start the wrong file."""
    local = local_path(exe)
    return [cmd_exe(), "/c", "start", "", _windows_form(local if local else exe)]


def direct_exe_dir(exe):
    """The folder to start the game from, in **local** form: what a Linux `Popen(cwd=…)` can enter.

    It is the game's own folder, because Madden resolves its data files there — and it has to be
    the WSL form of it: the old code returned `C:\\Games` for a Windows-form exe, which a Linux
    `Popen` cannot change into (audit-codex P2)."""
    local = local_path(exe)
    return os.path.dirname(local) if local else None


DATAPATH_FILE = "datapath"       # MMC v1.1.0.7 + EA AntiCheat: the live pack file beside the exe
DATAPATH_OLD = "datapath.old"    # MMC's older record of the pack the game actually reads


def _datapath_pack_name(text):
    """The pack a `datapath`/`datapath.old` line names: the segment after `ModData`, or None.

    One line, absolute or relative, either separator (MMC writes
    `C:\\Program Files\\EA Games\\Madden NFL 27\\ModData\\Mu Tune`). A file that names no `ModData`
    pack is no answer at all."""
    parts = [part for part in re.split(r"[\\/]+", str(text or "").strip().strip('"').rstrip("\\/"))
             if part]
    lowered = [part.lower() for part in parts]
    if "moddata" not in lowered:
        return None
    rest = parts[lowered.index("moddata") + 1:]
    return rest[0] if rest else None


def read_datapath_file(install, since=None, name=DATAPATH_FILE):
    """One of MMC's pack records beside `install`'s exe, and whether it is this launch's.

    Under MMC v1.1.0.7 + EA AntiCheat, `Madden27.exe` is started as a plain `"Madden27.exe"` with
    **no** `-dataPath`, and MMC names the pack in `<install>\\datapath` instead (live PC-1 read,
    M-3001: 55 bytes, `...\\ModData\\Mu Tune`). `Madden27.exe`'s `dpapi.dll` then **consumes** that
    record by renaming it to `<install>\\datapath.old`, so after a modded launch `datapath` is absent
    and `datapath.old` is the record the game read (audit-cp M-3037). `name` selects which record to
    read — the default `datapath`, or `DATAPATH_OLD` — and both are read for a launch's receipt.

    The files **persist after the game exits**, so a stale one from an earlier pack must not pass:
    with `since` (the launch start in `time_ns`) the answer carries `fresh`, and the same 2 s
    `CLOCK_TOLERANCE_NS` the applied tree's receipt uses is applied, because WSL and NTFS disagree
    by a fraction (audit-cp M-3004).

    Returns `{"path", "present", "text", "mtime_ns", "fresh"}`. `fresh` is None without `since`.
    A missing or unreadable file is `present: False` / `text: None`, never an exception. `install`
    is required: with no install there is nothing to read, so nothing on the PC is touched.
    `read_datapath_files` reads both records at once."""
    answer = {"path": None, "present": False, "text": None, "mtime_ns": None, "fresh": None}
    if not install:
        return answer
    path = Path(install, name)
    answer["path"] = str(path)
    try:
        stat = path.stat()
    except OSError:
        return answer
    answer["present"] = True
    answer["mtime_ns"] = stat.st_mtime_ns
    if since is not None:
        answer["fresh"] = stat.st_mtime_ns + CLOCK_TOLERANCE_NS >= since
    try:
        answer["text"] = path.read_text(errors="replace").strip().strip('"') or None
    except OSError:
        answer["text"] = None
    return answer


def read_datapath_files(install, since=None):
    """Both of MMC's records beside `install`'s exe, each as `read_datapath_file` reads it.

    `{DATAPATH_FILE: {...}, DATAPATH_OLD: {...}}`. A launch needs both: a still-present `datapath`
    means the game did **not** consume the pack (vanilla), and only an absent `datapath` with a
    present, fresh `datapath.old` naming the pack proves consumption (audit-cp M-3037). The combined
    dict is what `data_path_provenance` accepts, and `launch` also records each half on
    `result.json` (`data_path_file`, `data_path_old_file`)."""
    return {DATAPATH_FILE: read_datapath_file(install, since=since),
            DATAPATH_OLD: read_datapath_file(install, since=since, name=DATAPATH_OLD)}


def applied_pack_name(install):
    """The pack `install` has applied, from MMC's own `datapath` (then `datapath.old`), or None.

    MMC renames the vanilla data path and leaves `datapath.old` naming the pack's `ModData` folder
    (`ModData\\Mu Tune`); MMC v1.1.0.7 + EA AntiCheat writes the live `datapath` file instead, and
    the game reads that folder because of it (live PC-1 read, M-3001;
    `docs/reference/NEWSROOM_PARALLEL_WEEK4_TIMING.md:24`,
    `docs/reference/P4_06_SUPERSIM_TUNE.md:80`). `datapath` is preferred and `datapath.old` is the
    fallback, so both MMC versions answer. This is the **staged** record — what MMC has prepared for
    the next start, read by the direct route before it launches. Whether the running game consumed
    it is a different question: `Madden27.exe` renames `datapath` to `datapath.old` as it reads it,
    so `data_path_provenance` requires the rename, not this file
    (audit-cp M-3037). It is the project's only measured evidence of **which** pack is applied: the
    manager's `SelectedPack` is explicitly not the applied pack
    (`pipeline/mod_packs.py` `pack_fingerprint`), and two populated `ModData` folders cannot say
    which one the game will read (audit-codex P1, M-1995). A file that names no `ModData` pack is
    no answer at all. Read-only; a **missing** file is simply no answer, while a file that is present
    but unreadable (a directory, a lock) answers None rather than falling back to `datapath.old`
    (audit-cp M-3011 LOW-1)."""
    if not install:
        return None
    for name in (DATAPATH_FILE, DATAPATH_OLD):
        try:
            text = Path(install, name).read_text(errors="replace").strip().strip('"')
        except FileNotFoundError:
            continue        # absent: the other name may answer (audit-cp M-3011 LOW-1)
        except OSError:
            # Present but unreadable (a directory, a lock, a permission refusal): that is this
            # file's answer, not a licence to read the older one (audit-cp M-3011 LOW-1).
            return None
        # Present: it is the answer, even when it names no pack — never silently the older file's.
        return _datapath_pack_name(text)
    return None


def direct_exe_state(pack, exe, packs=None, moddata=None, reader=None):
    """Whether the direct route can start `pack` from `exe`, and what it found.

    The route skips the Mod Manager, so nothing applies the pack for it: it needs positive
    evidence that `pack` is the pack the game reads **now**. Four pieces, all read from the
    supplied exe's own install (a different install has a different `ModData`):

    * `exists` — the exe on the local filesystem (`local_path`, so Windows and WSL forms both work);
    * `present` — the manager's config holds the pack;
    * `moddata` — `<install>/ModData/<pack>` can be read and holds files;
    * `active` — `datapath` (MMC v1.1.0.7, M-3001) or its older twin `datapath.old` names that same
      pack.

    `applied` is True only when the tree holds files *and* `active` is this pack. Each field is
    True/False/None, where None means "unreadable", and for this route an unknown is a refusal
    like a negative: MMC's own launch may proceed on no proof (it applies the pack as it starts),
    but a direct start would silently run whatever was applied last (audit-codex P1)."""
    local = local_path(exe) if exe else None
    exists = None
    if local:
        try:
            exists = Path(local).is_file()
        except OSError:
            exists = None
    install = Path(local).parent if local else None
    state = packs if packs is not None else pack_state(
        pack, reader=reader, moddata=moddata, install=install)
    written = state.get("moddata") if isinstance(state, dict) else None
    active = state.get("active") if isinstance(state, dict) else None
    files = written.get("files") if isinstance(written, dict) else None
    applied = None
    if files is not None:
        if files <= 0:
            applied = False
        elif active is not None:
            applied = norm(active) == norm(pack)
    return {"route": "direct-exe", "exe": str(exe) if exe else None, "local": local,
            "install": str(install) if install else None, "exists": exists, "pack": pack,
            "present": None if not isinstance(state, dict) else bool(state.get("present")),
            "applied": applied, "active": active, "moddata": written,
            "config": state.get("config") if isinstance(state, dict) else None}


def direct_exe_refusal(pack, state):
    """Why the direct route cannot start, or None when it can (checked before any key or start).

    The apply itself is MMC's, once — the route only proves that it happened, because starting the
    exe is what skips the manager. Unknown is a refusal here, not a pass: a config that cannot be
    read, a `ModData` tree that cannot be read, or an applied-pack identity that is missing or
    names another pack all mean the route cannot show what the game will load (audit-codex P1).
    Each message names what to fix."""
    if not state.get("exe"):
        return ("the direct route (--direct-exe) names no executable: pass the installed "
                f"{DIRECT_EXE_NAME}")
    if state.get("exists") is False:
        return (f"the direct route's exe {state['exe']} is not on this machine: pass the "
                f"installed {DIRECT_EXE_NAME} (a Windows or WSL path; it is read as "
                f"{state.get('local') or 'that path'})")
    written = state.get("moddata") if isinstance(state.get("moddata"), dict) else {}
    files = written.get("files")
    if state.get("present") is None:
        return (f"the direct route could not read the Mod Manager's config "
                f"({state.get('config') or 'manager_config.json'}), so it cannot prove the pack "
                f"{pack!r} is applied: start through MMC once (`launch --pack {pack}`) applies it, "
                f"or point MMC_CONFIG at the manager's own config, then launch again")
    if state.get("present") is False:
        return (f"the direct route needs the pack {pack!r} applied, and the Mod Manager's config "
                f"does not hold it: add it and apply it through MMC once, then launch again")
    if state.get("moddata") is None or files is None:
        return (f"the direct route could not read the pack {pack!r}'s applied tree "
                f"({(state.get('install') or 'the game install')}\\ModData\\{pack}), so it cannot "
                f"prove the pack is applied: apply it through MMC once (`launch --pack {pack}` "
                f"applies and starts it), or point MU_MODDATA_DIR at that install, then launch again")
    if files <= 0:
        return (f"the direct route needs the pack {pack!r} already applied, and "
                f"{written.get('path') or 'its ModData tree'} holds no files: apply it through MMC "
                f"once (`launch --pack {pack}` applies and starts it), then start with --direct-exe")
    if state.get("active") is None:
        return (f"the direct route cannot prove which pack is applied: "
                f"{(state.get('install') or 'the game install')}\\{DATAPATH_FILE} (or {DATAPATH_OLD}) "
                f"is missing or names no ModData pack, so the start could load whatever MMC applied "
                f"last — apply {pack!r} through MMC once, then launch again")
    if norm(state.get("active")) != norm(pack):
        return (f"the pack MMC has applied is {state['active']!r}, not {pack!r} "
                f"({(state.get('install') or 'the game install')}\\{DATAPATH_FILE} or "
                f"{DATAPATH_OLD}): apply {pack!r} through MMC once (`launch --pack {pack}`), then "
                f"start with --direct-exe")
    return None


def _direct_exe_runner(exe):
    """The default callable that starts the game's own exe (Seat 2 or local).

    The direct twin of `_default_launch_runner`: a detached child with its own session and its
    streams dropped, so WSL interop returns as soon as the command is issued and `_wait_window`'s
    caps judge the launch from there. A start that cannot happen at all still fails inside
    `LAUNCH_SETTLE` and reads as the same refusal (`_launch_refusal`). Both seats get the path in
    the form they need: the local child the canonical local one, the seat bridge the Windows one."""
    if win.seat_url() is not None:
        exe_win = win.to_windows_path(local_path(exe))
        return lambda _argv: win.call(["run", "--exe", exe_win])

    def start(argv):
        proc = subprocess.Popen(argv, cwd=direct_exe_dir(exe), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        try:
            code = proc.wait(timeout=LAUNCH_SETTLE)
        except subprocess.TimeoutExpired:
            return                       # alive and running: the caps judge the launch from here
        if code:
            raise subprocess.CalledProcessError(code, argv)
    return start


class _LaunchRun:
    """Run the launch callable off the caller's thread so the launch caps can observe it.

    The runner itself can block for the whole launch (`cmd.exe /c start` waits on MMC's process
    tree, and a caller may inject a runner of its own): called inline, `_start_madden` never
    reached `_wait_window`, which is where `--launch-stall`/`--launch-grace`/`--launch-timeout`
    live (audit A1 HIGH-1). Here the call runs on a daemon thread, `_start_madden` waits only
    `LAUNCH_SETTLE` for an immediate failure, and the window wait starts either way.
    """

    def __init__(self, run, argv):
        self.error = None
        self._done = threading.Event()
        self.thread = threading.Thread(target=self._body, args=(run, argv), daemon=True,
                                       name="pilot-launch")
        self.thread.start()

    def _body(self, run, argv):
        try:
            run(argv)
        except BaseException as exc:     # noqa: BLE001 - reported to `_start_madden` as the refusal
            self.error = exc
        finally:
            self._done.set()

    def settled(self, seconds=LAUNCH_SETTLE):
        """The runner's own exception when it has already failed, else None."""
        self._done.wait(max(0.0, seconds))
        return self.error if self._done.is_set() else None


def _launch_receipt(direct_exe, timeout, launch_grace, launch_stall, load_stall):
    """The route and the four caps a launch records — for `_start_madden` and a preflight refusal.

    A launch that is refused *before* `_start_madden` (the preflight, M-1843) still records which
    route was asked for and what the caps were, so a refused direct start is never read as an MMC
    one (audit-codex P2, M-1995)."""
    return ("direct-exe" if direct_exe is not None else "mmc",
            {"timeout": timeout, "grace": launch_grace, "stall": launch_stall,
             "load_stall": load_stall})


def _start_madden(pilot, pack, run, madden_running, manager_running, timeout, progress,
                  launch_grace=MANAGER_EXIT_GRACE, launch_stall=LAUNCH_STALL,
                  load_stall=LOAD_STALL, direct_exe=None, packs=None, keep_splash=False):
    """The launch half of `launch`, shared with boot-game: start Madden with `pack` unless it
    already runs, wait for its window, then press through the catalogued cold boot to a menu.
    Returns ``(screen, argv, refusal)``; `refusal` is the manager-open message, else None.

    The default runner lives here, not only in `launch`: every caller that asks for a start gets
    one (M-0963 A1). `boot_game` passes its `run` straight through and the live CLI passes none, so
    with the default only in `launch` every real cold boot died on `run(argv)` with
    `TypeError: 'NoneType' object is not callable` before result.json/handback.json were written.

    **One wait budget** (audit-h5 F2): the window wait and the menu wait share `timeout`, measured
    from before the start, instead of each getting a fresh `timeout` (up to 2 × the caller's number).

    **The start runs off this thread** (audit A1 HIGH-1): a runner that blocks — `cmd.exe /c
    start` on an MMC waiting for an elevation — must not keep the caps from seeing it. Only an
    immediate failure (`LAUNCH_SETTLE`) is read as the refusal below; a runner still alive after
    that is a launch in progress and the window wait's own caps judge it.

    The command always carries `pack`, and the receipt fingerprints that same pack (audit-h5 F1):
    the `MU_LAUNCH_TASK` route (`task_launch_command`) reads the task's own XML back and refuses when
    it would launch another pack, so a task can never start one pack while the receipt names another.

    **The start route is recorded** (`launch_start`, audit-cp M-3037): `"task:<name>"` for the
    elevated scheduled task, `"cmd-start"` for `cmd /c start MMCModManager -launch`, `"seat-agent"`
    when the Seat 2 bridge takes the start, `"direct-exe"` for `--direct-exe`, and
    `"already-running"` when this run started nothing. M-3036 measured the scheduled task 7/7
    modded against `cmd-start` 4/5 vanilla, so the receipt says which one ran.

    **`direct_exe` is the opt-in direct route** (M-1987, `--direct-exe`): the game's own exe is
    started instead of `MMCModManager -launch`, so there is no `EALauncher`/RTP hand-off. Because
    MMC is what applies the pack, the route first proves the apply is still there
    (`direct_exe_state`/`direct_exe_refusal`: config membership, a nonempty `ModData/<pack>` under
    the exe's own install, and `datapath.old` naming that same pack) and refuses before anything
    is started when any of it is missing or unreadable. There is no manager to watch, so
    `--launch-grace`/`--launch-stall` have nothing to observe on this route; the window and menu
    budgets are the same ones, and the four caps are recorded with the route on `result.json`
    (`launch_route`, `launch_caps`).

    **The EA splash is dismissed on sight** (JR 2026-11-19; `--keep-splash` suppresses it): the
    pre-launch clear runs here, after every refusal that would make it pointless (the preflight,
    boot-game's save and sha guards, the manager-open message), and the first poll of the window wait
    that sees `Madden27.exe` kills the splash holders. The receipt says what was found, ended and
    deliberately left (`splash` on `result.json`, and on a launch refusal beside it). It never fails
    a launch — an absent helper is a no-op, a machine that cannot read the process list is recorded
    as unreadable, and a refused (elevated) kill is recorded with `access_denied` and the run carries
    on; the one exception is a stale helper this clear could not end, which is refused **before** the
    start so the operator can act. Every read and kill goes through the run's driver, so a dry run
    sends none (audit-10 F1). See `MADDEN_FAILURES.md`'s shared-RTP-splash entry for why the splash
    stays otherwise."""
    route, caps = _launch_receipt(direct_exe, timeout, launch_grace, launch_stall, load_stall)
    running = (madden_running or _madden_running)()
    progress.update(launch_route=route, launch_caps=caps)
    if route == "direct-exe":
        progress.update(direct_exe=str(direct_exe),
                        direct_state=direct_exe_state(pack, direct_exe, packs=packs))
        if not running:
            # Recorded before the refusal too: this run's route is the direct start, and a refused
            # direct launch must not read as an MMC one (audit-cp M-3037).
            progress.update(launch_start="direct-exe")
            why = direct_exe_refusal(pack, progress["direct_state"])
            if why:
                return None, [], why
    default_runner = run is None
    if default_runner:
        run = _direct_exe_runner(direct_exe) if route == "direct-exe" else _default_launch_runner(pack)
    argv = []
    if running:
        # The route this launch actually took, always on the receipt (audit-cp M-3037): the launch
        # was not started by this run at all.
        progress.update(launch_start="already-running")
    else:
        if route == "direct-exe":
            argv = direct_exe_command(direct_exe)
            progress.update(launch_start="direct-exe")
        else:
            # `MU_LAUNCH_TASK` opts into an elevated scheduled task that runs the same MMC as admin and
            # so never raises the UAC prompt (JR 2026-11-21; the task's XML is proved to launch this
            # pack, audit-h5 F1). Unset, this is the direct start it always was.
            task_argv, task_why = task_launch_command(pack)
            if task_why:
                return None, [], task_why
            if task_argv:
                argv = task_argv
                progress.update(launch_start=f"task:{os.environ[LAUNCH_TASK_ENV].strip()}")
            else:
                argv = launch_command(pack)
                # The default runner hands the start to the Seat 2 bridge when one is reachable, so
                # the receipt says which start ran (M-3036 measured the two routes' mod loading apart).
                seat = default_runner and win.seat_url() is not None
                progress.update(launch_start="seat-agent" if seat else "cmd-start")
    cwd = direct_exe_dir(direct_exe) if route == "direct-exe" else launch_cwd()
    progress.update(pack=pack, command=argv, already_running=bool(running), cwd=cwd)
    # The run's own driver answers every splash read and kill, so a dry run's scripted driver is
    # the one that does and nothing real is ended (audit-10 F1).
    caller = getattr(getattr(pilot, "driver", None), "call", None)
    dry_run = bool(getattr(pilot, "dry_run", False))
    # The splash dismissal (JR 2026-11-19): created for every route, so a game this run launches and
    # a game that was already up are both handled. It does nothing until `Madden27.exe` exists, and
    # it rides the window wait's own poll, so there is no second wait to budget.
    splash = _SplashWatch(keep=keep_splash, caller=caller, dry_run=dry_run)
    # The offline splash's button (JR 2026-11-29). It rides the same poll as the dismissal, reads
    # the splash window itself (the wait's own reads are filtered to Madden's title) and presses the
    # phrase by mouse — the one action the guarded key path cannot take on a non-Madden window.
    def _offline_windows():
        if caller is None:
            return []
        return caller(["windows", "--title", OFFLINE_SPLASH_TITLE]).get("windows", [])

    def _offline_click():
        # `--screen`, not `--title`: the splash's visible dialog is a child of a layered full-screen
        # window and has no top-level surface of its own (measured 2026-11-29). The anchors are what
        # prove the phrase belongs to that dialog and not to some other window's text.
        if caller is None:
            raise RuntimeError("no driver to click with")
        argv = ["click", "--screen", "--phrase", OFFLINE_CONTINUE_PHRASE]
        for anchor in OFFLINE_ANCHORS:
            argv += ["--anchor", anchor]
        return caller(argv)

    # **Off by default** (audit-cp M-2953 H2): both reads are needed — an explicit
    # `MU_PILOT_OFFLINE_CONTINUE=1` **and** a box that reports `MU_BOX=pc2` — so a PC-1 launch (online,
    # and the box with the agent terminals) records `skipped: "not enabled"` and sends no click argv.
    enabled, why = offline_continue_optin()
    offline = _OfflineContinue(windows=_offline_windows, click=_offline_click,
                               keep=keep_splash, dry_run=dry_run,
                               enabled=enabled, skipped_why=why)
    manager = None
    if not running:
        if (manager_running or _manager_running)():
            return None, argv, MANAGER_OPEN_WHY
        # The manager is watched only when this run started it: an early hand-back (M-1783) is about
        # a manager that exited after handing the launch to EA, never about a manager nobody started.
        # The direct route starts no manager at all, so its window wait has nothing to watch.
        if route != "direct-exe":
            manager = manager_running or _manager_running
    # The pre-launch clear runs HERE, not before the refusals (audit-10 F3): every refusal that would
    # make it pointless — the preflight in `launch`/`boot-game`, boot-game's save and sha guards, the
    # manager-open message above — has already returned, so a run that refuses anyway kills nothing.
    # It is still before the start, which is what it is for, and it records what it saw even when the
    # game is already running (then it clears nothing: that helper belongs to the live launch).
    prelaunch = clear_splash_before_start(keep_splash, caller=caller, dry_run=dry_run)
    # The receipt is the **live** dict from here on, and both halves are on it before the window
    # wait (M-3086 gap 1): a launch that stops inside `_wait_window` (no window, a manager stall)
    # used to write only `splash.prelaunch`, because `offline_continue` was merged after the wait
    # that raised — so a failed launch could not say whether the offline press was skipped or lost.
    splash.receipt["prelaunch"] = prelaunch
    splash.receipt["offline_continue"] = offline.receipt
    progress.update(splash=splash.receipt)
    # One budget for the window wait and the menu wait together, measured from before the start
    # (audit-h5 F2). The clear above is setup, not the start, so it is not spent from it.
    deadline = pilot.clock() + timeout
    if not running:
        uncleared = prelaunch.get("uncleared") or []
        if uncleared:
            # The one case where the operator must act: the clear could not end a stale helper (an
            # elevated one), so the hand-off would land behind it again.
            failed = ", ".join(uncleared)
            return None, argv, (
                f"{EA_HELPER_WHY} — the pre-launch clear could not end it ({failed}): close it by "
                f"hand (Task Manager) or approve the elevation, then launch again")
        why = _launch_refusal(_LaunchRun(run, argv).settled(),
                              direct_exe if route == "direct-exe" else None)
        if why:
            return None, argv, why
        pilot.loaded_franchise = None
        if getattr(pilot, "loaded_state_path", None) is not None and not getattr(pilot, "dry_run", False):
            clear_loaded_franchise(pilot.loaded_state_path)
    _wait_window(pilot, timeout, deadline=deadline, manager_running=manager, grace=launch_grace,
                 stall=launch_stall,
                 manager_progress=(lambda: manager_progress(pack)) if manager else None,
                 splash=splash, offline=offline)
    # Both halves are already on the live receipt; this keeps the local name truthful for a caller
    # that reads `progress` after the wait.
    progress.update(splash=splash.receipt)
    _, screen = wait_menu(pilot, max(1.0, deadline - pilot.clock()), stall=load_stall,
                          cold_start=not running)
    return screen, argv, None


def _launch_refusal(error, direct_exe=None):
    """The M-1349 F1 refusal for a launch that could not start, or None.

    A missing cmd.exe/manager folder (`OSError`) or a non-zero exit is not a `PilotStop`, so it
    used to escape `boot_game`/`launch` and the `@job` wrapper as a traceback with no result.json
    and no handback.json. It is a refusal: nothing was pressed. Anything else the runner raised is
    re-raised: a bug in a caller's runner is not a machine state.

    `direct_exe` names the route the failure came from: a direct start that cannot happen names
    that exe and the folder it runs in, never the Mod Manager, which the route never starts
    (audit-codex P2, M-1995)."""
    if error is None:
        return None
    if not isinstance(error, (OSError, subprocess.CalledProcessError, win.WinError)):
        raise error
    if direct_exe is not None:
        return (f"couldn't start {direct_exe} on the direct route ({error}); nothing was pressed "
                f"— check that the game's exe and its folder ({direct_exe_dir(direct_exe)}) are "
                f"readable from this seat")
    return (f"couldn't start Madden with the MMC Mod Manager ({error}); nothing was "
            f"pressed — check cmd.exe/PATH and the manager folder ({launch_cwd()})")


# ------------------------------------------------------------------------------- sim_season
def _bye_week(frame, screen):
    """True when the hub is on the user team's bye week, whichever tab the run opened on.

    The Weekly Hub shows nothing but BYE WEEK that week (catalog HUB_BYE), and the GAMEDAY tab
    carries the same words where the matchup line would be — so a run that opens on GAMEDAY is
    still on a bye, and its GAMEDAY frame has no header at all (check-d, 2026-11-12, M-0855)."""
    if screen == "HUB_BYE":
        return True
    return screen in HUBS and frame is not None and frame.has("BYE WEEK")


def _week_now(pilot, allow_unreadable=False):
    """Read the week/phase header from the current hub, then the Gameday tab, then the Weekly Hub.

    Gameday carries the header too (including the year-less postseason phase, "WILDCARD WEEK").
    Stuck when every header is unreadable (a bye week shows only BYE WEEK; the season loop passes
    allow_unreadable and counts instead). A bye week is a stop, not an unreadable header, and it
    is read from whichever hub tab the run opened on: the Weekly Hub *is* HUB_BYE that week, so
    the hub is stepped one tab and read where the run lands rather than chased by name.

    One look is not enough even with the band read (P8-12 LV1): Windows OCR drops the lone week
    digit on most looks, and the header band's pixels only rescue the looks where it dropped it,
    so up to `WEEK_LOOKS` more hub frames are read before the safe hand-back. Every frame goes
    through `read_header`, which takes the digit from the frame's own band when the words lost
    it. A landing is read only on a hub (`HUBS`), and once the run is on the Weekly Hub the extra
    looks take no key: the tabs past it carry no header at all, so pressing on only moved the hub
    to MANAGE ROSTER / LEAGUE / OPTIONS (audit M-1395 F3)."""
    frame, screen = pilot.look()
    if _bye_week(frame, screen):
        return None                  # a bye week's hub carries no week number at all
    head = read_header(frame)
    unread = head is None or _week_header_unread(head)
    if head is None:
        with patience(pilot, 120, 1.0):
            frame = pilot.goto("HUB_GAMEDAY")
        if _bye_week(frame, pilot.screen):
            return None
        head = read_header(frame)
        unread = head is None or _week_header_unread(head)
    landed = pilot.screen
    looks = 0
    with patience(pilot, 20, 1.0):
        while unread and looks < WEEK_LOOKS:
            # The Weekly Hub is one tab from GAMEDAY, but the target doesn't exist on a bye week
            # (the Weekly Hub *is* HUB_BYE): goto ping-ponged on it for 62 steps and stopped the
            # season (check-d, 2026-11-12, M-0855), so the tab is stepped and the landing read.
            looks += 1
            if landed == "HUB_WEEKLY":
                frame, landed = pilot.look()          # already the header's own tab: look again
            else:
                pilot.press("tab_next", wait=1.0)
                frame, landed = pilot.look()
            if _bye_week(frame, landed):
                return None
            if landed in HUBS:
                head = read_header(frame)
                unread = head is None or _week_header_unread(head)
    if unread and not allow_unreadable:
        pilot.stop("can't read the week header (2026. WEEK N) on the hub", Stuck)
    return head


def _snapshot(save_path):
    import tempfile
    from pipeline.watch_save import snapshot_save
    folder = tempfile.mkdtemp(prefix="pilot_week_")
    try:
        snap = snapshot_save(str(save_path), folder)
        with open(snap) as fh:
            return json.load(fh)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


class _SaveWeek(int):
    """A save week that also carries the save's calendar year, so the catch-up can refuse a save
    whose season disagrees with nfl_mirror_settings. It is still an int for every other caller."""

    year = None


def _save_week(save_path):
    """The save's current Mu week from the save file (the fallback when the hub shows BYE WEEK).

    `.year` carries the save's calendar year (a bare int otherwise). The Pro Bowl, Madden's
    no-game progression stop, reads as Mu week 22 rather than None so the catch-up can advance
    it by the one step it is; the preseason and offseason still read as None."""
    try:
        head = _save_header(save_path)
    except Exception:  # noqa: BLE001 - a fallback; the hub header remains the first source
        return None
    if head is None:
        return None
    week = head.get("week")
    if week is None:
        if head.get("phase") != "PRO BOWL":      # `_save_header`'s name, from PLAYOFF_PHASES
            return None
        week = PRO_BOWL_WEEK
    value = _SaveWeek(int(week))
    value.year = head.get("year")
    return value


def _state_from_reader(reader, save_path):
    """Normalise a week reader to {"year", "week", "phase"}.

    _save_week returns an int carrying `.year`; a dict from _save_header is used as is; a plain
    injected int (the older test contract) carries no year, so only the week guard applies."""
    value = reader(save_path)
    if value is None:
        return None
    if isinstance(value, dict):
        week = value.get("week")
        return {"year": value.get("year"), "week": None if week is None else int(week),
                "phase": value.get("phase")}
    return {"year": getattr(value, "year", None), "week": int(value), "phase": "WEEK"}


def _year_mismatch(state, season):
    """True when the save names a calendar year other than the mirror's season."""
    year = (state or {}).get("year")
    if year is None:
        return False
    try:
        return int(year) != int(season)
    except (TypeError, ValueError):
        return True


# The save's own `week_type` -> the phase the walk compares against `season_loop.IN_SEASON_PHASES`.
# Every value but `PRESEASON` must be one the season walk stays in (the stage loop owns the
# preseason), which `tests/test_season_loop.py` pins: `probowl` was missing, so a Pro Bowl read
# from the save fell through to `PROBOWL` and would have ended the walk before the Super Bowl
# (M-3229 LOW-1). `CONFERENCE` is the save's name for the conference championship; the hub calls
# it `CHAMPIONSHIP SUNDAY`.
PLAYOFF_PHASES = {"wildcardplayoff": "WILDCARD", "divisionalplayoff": "DIVISIONAL",
                  "conferenceplayoff": "CONFERENCE", "conferencechampionship": "CONFERENCE",
                  "superbowl": "SUPER BOWL", "probowl": "PRO BOWL", "preseason": "PRESEASON"}


def season_year_mismatch(header, year):
    """(the header's year, the asked year) when a season walk was handed the wrong season, else None.

    audit-c1's M-4446 run-driver MED, from the M-4438 episode: the RPLY driver was resumed as
    `--resume 2027 2028`, its year loop walked one week labelled "2027" on a 2028 save, and
    nothing in the pilot compared the two. A season driver calls this on the save's own header
    (`_save_header`) before it walks: a header that names a different year is a refusal. A header
    with no year (an offseason stage the save reader cannot place) is not compared — there is
    nothing to disagree with."""
    if not header or year is None:
        return None
    found = header.get("year")
    if found is None:
        return None
    try:
        found, wanted = int(found), int(year)
    except (TypeError, ValueError):
        return None
    return None if found == wanted else (found, wanted)


def require_season_year(header, year, save=None):
    """The season drivers' entry guard: refuse a walk whose save is in another season.

    `header` is the named save's own read (`_save_header`), taken by the driver before its walk.
    A mismatch raises `SystemExit` the way every driver preflight refusal does, naming both the
    save's year and the year that was asked for, so a resumed year loop cannot walk the next
    season under the last one's label (M-4438, M-4446)."""
    mismatch = season_year_mismatch(header, year)
    if mismatch is not None:
        raise SystemExit(f"refused: {save or 'the save'} reads {mismatch[0]}, not the "
                         f"{mismatch[1]} this season was asked to walk")
    return header


def _save_header(save_path):
    """The save's own week/phase (the fallback when the postseason hub shows no header at all)."""
    from pipeline.load_save import current_week
    try:
        snap = _snapshot(save_path)
    except Exception:  # noqa: BLE001
        return None
    s = snap.get("season") or {}
    year = s.get("calendar_year")
    if str(s.get("stage") or "").lower() == "offseason":
        idx = s.get("week_index")
        return {"year": year, "phase": "OFFSEASON", "week": None, "stage": idx,
                "stop": OFFSEASON_STOPS.get(idx, f"OFFSEASON_WEEK_{idx}")}
    if str(s.get("week_type") or "") == "PreSeason":
        # Madden's preseason hub header reads "2027. WEEK 1", the same shape as a regular-season
        # week, so the save is the only thing that can tell them apart; the stage is the week.
        idx = s.get("week_index")
        return {"year": year, "phase": "PRESEASON", "week": None, "stage": idx,
                "stop": f"PRESEASON_{idx}"}
    week = current_week(snap)
    if week is not None:
        return {"year": year, "phase": "WEEK", "week": week}
    wt = str(s.get("week_type") or "")
    if wt:
        return {"year": year, "phase": PLAYOFF_PHASES.get(wt.lower(), wt.upper()), "week": None}
    return None


def _stop_key(head):
    """What a stop is, for "did the advance move?" — the header, the week, or the offseason stage."""
    if not head:
        return None
    return (head.get("year"), head.get("phase"), head.get("week"), head.get("stage"))


_PHASE_ORDER = {"WILDCARD": 19, "DIVISIONAL": 20, "CONFERENCE": 21, "PRO BOWL": 22, "SUPER BOWL": 23}


def _inseason_order(head):
    """Order an in-season or playoff stop by game week (1..18, 19..21, Pro Bowl=22, Super Bowl=23)."""
    if not head:
        return None
    phase = head.get("phase")
    if phase == "WEEK":
        return head.get("week")
    return _PHASE_ORDER.get(phase)


def _same_year(by, ay, allow_next=False):
    if by is None or ay is None:
        return True
    return ay in (by, by + 1) if allow_next else ay == by


def _week_goes_backwards(before, after):
    """True when two WEEK reads in one season show the advance moving backwards.

    audit-c1 M-4441 F4: `advance` wrote `status: ok` for `from {2028, WEEK, 18}` to
    `{2028, WEEK, 17}` — same year, one week earlier. One of the two reads is wrong (the live
    case read a drawn `WEEK 16` as 18 before the advance and then 17), so the walk's own week is
    untrustworthy and the receipt must not say the stop moved. Two different years are left to
    `_is_expected_next_stop` (the week-18 → next-season week-1 edge), as is an unchanged read —
    that is the "left the stop where it was" stop, which fires when the save did not move either
    and is deliberately followed when the save did (a hub that has not repainted yet)."""
    if not before or not after:
        return False
    if before.get("phase") != "WEEK" or after.get("phase") != "WEEK":
        return False
    bw, aw = before.get("week"), after.get("week")
    if not isinstance(bw, int) or not isinstance(aw, int):
        return False
    by, ay = before.get("year"), after.get("year")
    if by is not None and ay is not None and str(by) != str(ay):
        return False
    return aw < bw


def _is_expected_next_stop(before, after):
    """True when `after` is the immediate next stop after `before` (or cannot be compared).

    Used by `advance` to refuse a multi-stop jump (for example FREE_AGENCY -> PRESEASON or
    PRO_DAY -> RECAP_UDFA) before copying the autosave over the named save."""
    if not before or not after or _stop_key(before) == _stop_key(after):
        return True
    by, bp = before.get("year"), before.get("phase")
    ay, ap = after.get("year"), after.get("phase")
    bw = _inseason_order(before)
    if bw is not None:
        if bw == 23:
            return ap == "OFFSEASON" and after.get("stage") == 0 and _same_year(by, ay, allow_next=True)
        aw = _inseason_order(after)
        if aw is None:
            return False
        if not _same_year(by, ay, allow_next=(bw == 18 and aw == 19)):
            return False
        return aw == bw + 1 or (bw == 21 and aw == 23)
    if bp == "WEEK":
        return True
    if bp == "OFFSEASON":
        bs = before.get("stage")
        if bs not in STOP_ORDER:
            return True
        idx = STOP_ORDER.index(bs)
        if idx + 1 < len(STOP_ORDER):
            return _same_year(by, ay) and ap == "OFFSEASON" and after.get("stage") == STOP_ORDER[idx + 1]
        return ap == "PRESEASON" and after.get("stage") in (0, 1) and _same_year(by, ay, allow_next=True)
    if bp == "PRESEASON":
        bs = before.get("stage")
        if bs is None:
            return True
        if ap == "PRESEASON":
            return _same_year(by, ay) and after.get("stage") == bs + 1
        if _inseason_order(after) == 1:
            return _same_year(by, ay)
        return False
    return True


def _head_words(head):
    """A header read as words, for a stop reason that has to name the read it made ("2026 WEEK 3")."""
    if not head:
        return "no header"
    if head.get("phase") == "WEEK":
        return f"{head.get('year')} WEEK {head.get('week')}"
    return f"{head.get('year')} {head.get('phase')} {head.get('stop') or head.get('stage') or ''}".strip()


def _stop_rank(head):
    """A sortable position for a stop inside one season (preseason, weeks/playoffs, offseason)."""
    if not head:
        return None
    phase = head.get("phase")
    if phase == "PRESEASON":
        stage = head.get("stage")
        return (0, stage if isinstance(stage, int) else 0)
    if phase == "WEEK":
        week = head.get("week")
        return (1, week) if isinstance(week, int) else None
    if phase in _PHASE_ORDER:
        return (1, _PHASE_ORDER[phase])
    if phase == "OFFSEASON":
        stage = head.get("stage")
        if stage in STOP_ORDER:
            return (2, STOP_ORDER.index(stage))
        return (2, stage if isinstance(stage, int) else 0)
    return None


def _stop_is_forward(before, after):
    """True when `after` is a strictly later stop than `before` (any distance), for the stepped copy."""
    if not before or not after or _stop_key(before) == _stop_key(after):
        return False
    if _week_goes_backwards(before, after):
        return False
    by, ay = before.get("year"), after.get("year")
    if by is not None and ay is not None:
        try:
            by, ay = int(by), int(ay)
        except (TypeError, ValueError):
            by = ay = None
    br, ar = _stop_rank(before), _stop_rank(after)
    if by is not None and ay is not None:
        if ay < by:
            return False
        if ay > by:
            return True
        if br is not None and ar is not None:
            return ar > br
    if br is not None and ar is not None:
        return ar > br
    return True


def _save_first_verdict(before, after, *, hub_read=None, named_unchanged=True,
                        autosave_newer=True, one_stop=True, settle_looks=0,
                        autosave_written=True):
    """The save-first advance decision: may the autosave's stop replace the named save?

    **Authoritative-file rule (T-22, M-5328).** Before the advance press the named save file is
    the authority for `from`; after the advance and quit Madden's `<save>-AUTOSAVE` is the
    authority for `to`. The hub's OCR header is evidence only (`hub_read`), never a decision
    input. The autosave wins only when the named save did not change under us, the autosave's own
    header parses, the autosave was written during this advance (`autosave_written`; an old
    leftover file is refused), the autosave is newer than the named save, and its stop is the
    expected next stop (or, for the stepped copy after several chunks, strictly forward) and never
    backwards. Anything else refuses the copy and leaves the named save untouched.
    """
    if not before:
        return {"ok": False, "code": "before_unreadable",
                "why": "the named save's own header could not be read, so the advance has no "
                       "authoritative from-stop: refusing to copy the autosave"}
    if not named_unchanged:
        return {"ok": False, "code": "named_changed",
                "why": "the named save changed while the advance ran (its file stamp or contents "
                       "moved), so the autosave is not copied over it: refusing the copy and "
                       "handing back"}
    if not after:
        return {"ok": False, "code": "after_unreadable",
                "why": f"the autosave's own header could not be read after the advance (the named "
                       f"save holds {_head_words(before)}): the save-first advance cannot decide, "
                       f"so the named save is left untouched"}
    if not autosave_written:
        return {"ok": False, "code": "autosave_not_written",
                "why": f"the advance did not write the autosave (its file stamp and bytes are "
                       f"unchanged from before the press), so it is not this advance's result: "
                       f"refusing to copy it over the named save, which stays at "
                       f"{_head_words(before)}"}
    if _stop_key(after) == _stop_key(before):
        looks = f"{settle_looks} settle look{'s' if settle_looks != 1 else ''}"
        hub_moved = (hub_read is not None and _stop_key(hub_read) is not None
                     and _stop_key(hub_read) != _stop_key(before))
        if hub_moved:
            read = (f"the hub moved to {_head_words(hub_read)} but the save stayed at "
                    f"{_head_words(after)} after {looks}, so the sim ran and the save did not "
                    f"follow it")
        else:
            read = (f"the hub reads {_head_words(hub_read)} and the save reads "
                    f"{_head_words(after)} after {looks}, so neither moved")
        stop = before.get("stop") or before.get("phase")
        return {"ok": False, "code": "unchanged",
                "why": f"the advance left the stop where it was ({stop}): {read}"}
    if _week_goes_backwards(before, after):
        return {"ok": False, "code": "backwards",
                "why": f"the advance reads {_head_words(before)} -> {_head_words(after)}: a WEEK "
                       f"stop cannot go backwards in one season, so one of the two reads is wrong "
                       f"— handing back rather than recording an advance that did not happen"}
    if one_stop:
        if not _is_expected_next_stop(before, after):
            return {"ok": False, "code": "jumped",
                    "why": f"the advance jumped past the next stop "
                           f"({_head_words(before)} -> {_head_words(after)})"}
    elif not _stop_is_forward(before, after):
        return {"ok": False, "code": "not_forward",
                "why": f"the autosave's stop {_head_words(after)} is not ahead of the named "
                       f"save's {_head_words(before)}: refusing to copy it"}
    if not autosave_newer:
        return {"ok": False, "code": "stale",
                "why": "the autosave is not newer than the named save, so it is a stale file "
                       "from an earlier write: refusing to copy it over the named save"}
    return {"ok": True, "code": "ok", "why": None}


def _passive_hub_header(pilot):
    """The hub header on the frame already in hand, for evidence only — never presses or stops."""
    frame = getattr(pilot, "frame", None)
    if frame is None:
        return None
    return _proven_head(read_header(frame))


def _latest_save(save_path, auto_path):
    return auto_path if (auto_path.is_file() and (_mtime(auto_path) or 0) > (_mtime(save_path) or 0)) else save_path


def _settled_highlight(pilot, options, tries=8, wait=0.5):
    """The highlighted option once two looks in a row agree, or the last read."""
    last = None
    for _ in range(tries):
        cur = pilot.highlighted(labels=options)
        if cur is not None and cur == last:
            return cur
        last = cur
        pilot.sleep(wait)
        pilot.look()
    return last


def _move_highlight(pilot, label, options, presses=4):
    """Move onto `label` one verified press at a time.

    A single arrow press is sometimes lost (focus switch) and a second press on a stale frame
    overshoots (READY TO ADVANCE -> FORCE ADVANCE -> SIM TO MIDSEASON, JR 2026-11-10), so each
    press is followed by a settled re-read before another is allowed.
    """
    for _ in range(presses):
        cur = _settled_highlight(pilot, options)
        if cur == label:
            return True
        if cur not in options:
            return False
        pilot.press("down" if options.index(label) > options.index(cur) else "up")
        pilot.sleep(0.8)
        pilot.look()
    return _settled_highlight(pilot, options) == label


# The postseason rounds `read_header` names as a phase of their own (`week: None`). A round is a
# distinct point, so two reads of different rounds can be compared; a preseason week or an
# offseason stage is not (M-3137 N1).
POSTSEASON_ROUNDS = ("WILDCARD", "DIVISIONAL", "CONFERENCE CHAMPIONSHIP", "CHAMPIONSHIP SUNDAY",
                     "SUPER BOWL")


def _week_distinct(head):
    """True when a hub header read names a point two reads can be compared at (JR M-3116).

    A regular-season week (`phase "WEEK"` with an int week) or a postseason round is distinct. A
    preseason week and an offseason stage both read `week: None` with the same phase words for every
    one of them ("2026: PRESEASON WEEK 1" and "WEEK 2" are indistinguishable to `read_header`), so
    two such reads can never be told apart — `_sim_one_week` hands back rather than retry
    (M-3137 N1/N3).
    """
    if not head:
        return False
    if head.get("phase") == "WEEK":
        return isinstance(head.get("week"), int)
    return head.get("phase") in POSTSEASON_ROUNDS


def _same_week_read(a, b):
    """Whether two hub header reads name the same point (year, phase and week).

    Only called once `_week_distinct` holds for both reads: two preseason/offseason reads are never
    "the same week", they are "can't tell" (M-3137 N1).
    """
    if not _week_distinct(a) or not _week_distinct(b):
        return False
    return (a.get("year"), a.get("phase"), a.get("week")) == \
           (b.get("year"), b.get("phase"), b.get("week"))


_ADVANCE_OTHER_LABELS = frozenset({
    norm("READY TO ADVANCE"),
    norm("JUMP AHEAD"),
    norm("SIM TO MIDSEASON"),
    norm("SIM TO PLAYOFFS"),
    norm("NEXT WEEK"),
    norm("ADVANCE WEEK"),
})


_READY_TARGET = norm("READY TO ADVANCE")


def _has_force_like_row(frame):
    """True when the ADVANCE_MENU box holds a line resembling FORCE ADVANCE (fuzzy >= 0.6).

    Prevents a 4-row all-user menu whose FORCE ADVANCE row OCR mangled (e.g. `FORCEAWANCE`, or an
    unaliased typo) from being mistaken for a 3-row single-user menu. READY-like lines (including
    no-space `READYTOADVANCE`) are skipped so they are never misclassified as FORCE-like."""
    from difflib import SequenceMatcher
    target = norm("FORCE ADVANCE")
    words = getattr(frame, "words", None) or []
    ready_box = frame.find("READY TO ADVANCE") if words else None
    sim_box = frame.find("SIM TO MIDSEASON") if words else None
    if ready_box and sim_box:
        x0 = min(ready_box[0], sim_box[0]) - 40
        x1 = max(ready_box[0] + ready_box[2], sim_box[0] + sim_box[2]) + 80
        y0 = ready_box[1] - 20
        y1 = sim_box[1] + sim_box[3] + 20
        groups = {}
        for w in words:
            b = w.get("box")
            if not b:
                continue
            cx = b[0] + b[2] / 2
            cy = b[1] + b[3] / 2
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                groups.setdefault(w.get("line"), []).append(w)
        candidates = [
            " ".join(str(w.get("text") or "") for w in sorted(line, key=lambda w: w["box"][0]))
            for line in groups.values()
        ]
    else:
        candidates = list(getattr(frame, "lines", None) or [])
    for line in candidates:
        nl = norm(line)
        if not nl or nl in _ADVANCE_OTHER_LABELS:
            continue
        if SequenceMatcher(None, nl.replace(" ", ""), "READYTOADVANCE").ratio() >= 0.75:
            continue
        if SequenceMatcher(None, nl, target).ratio() >= 0.6:
            return True
    return False


def _three_row_advance_gap_ok(frame):
    """True when READY TO ADVANCE -> JUMP AHEAD vertical gap is under 4.0 READY box-heights.

    Measured 2.86-3.05 on genuine 3-row menus and >= 4.96 on 4-row menus (M-3704 F1)."""
    ready_box = frame.find("READY TO ADVANCE")
    jump_box = frame.find("JUMP AHEAD")
    if not ready_box or not jump_box or ready_box[3] <= 0:
        return False
    gap = (jump_box[1] - ready_box[1]) / ready_box[3]
    return 0 < gap < 4.0


def _force_advance_offered(frame, screen):
    """Whether this ADVANCE_MENU offers the all-user league's FORCE ADVANCE.

    The menu's second row is the item to press, but its own words are not reliable evidence: on
    every frame of the 2026 STAFF-week advance (2026-12-01, `p5-season-3x`) it OCRed as one word,
    `FORCEAWANCE`, so `frame.has("FORCE ADVANCE")` was false and the route fell through to READY
    TO ADVANCE, which an all-user league refuses by simply closing the menu — the advance read as
    "the advance left the stop where it was (STAFF)"
    (`data/tuning/seasons/p5loop3/stop_01/steps/0036_ADVANCE_MENU.json`; pressed by hand on the
    same frame, FORCE ADVANCE started the sim at once).

    A genuine 3-row menu (e.g. a fresh `league_setup` single-user week-1 save, `PSHD/week_01`
    `0034_ADVANCE_MENU.json`) has `READY TO ADVANCE`, `JUMP AHEAD`, and `SIM TO MIDSEASON` all
    readable, a READY->JUMP AHEAD gap under 4.0 READY box-heights, and no row resembling `FORCE
    ADVANCE` (fuzzy >= 0.6) in the menu box: only that positive evidence takes `READY TO ADVANCE`.
    A 4-row menu whose FORCE row mangled or dropped without all 3 rows + 3-row gap + clean menu
    box keeps the forced branch.
    """
    if frame.has("FORCE ADVANCE"):
        return True
    if (screen == "ADVANCE_MENU"
            and frame.has("READY TO ADVANCE")
            and frame.has("JUMP AHEAD")
            and frame.has("SIM TO MIDSEASON")
            and not frame.has("NEXT WEEK")
            and _three_row_advance_gap_ok(frame)
            and not _has_force_like_row(frame)):
        return False
    return screen == "ADVANCE_MENU" and frame.has("JUMP AHEAD") and not frame.has("NEXT WEEK")


# The live event's headline on the LIVE EVENT tab, as Windows OCR reads it: the tab word is the
# exact `FREE AGENT FRENZY`, and it is truncated to `FREE AGENT FRENZ` on most hub frames of
# `p5loop3` (2026-12-01). `Frame.has` matches whole words, so both readings are named.
LIVE_EVENT_TAB_WORDS = ("FREE AGENT FRENZ", "FREE AGENT FRENZY")

# The hours-remaining count beside it, as OCR reads it once the event runs: `IO HRS` (10 hours,
# `p5loopd/stop_01-5/0019`), `O HRS`, `10 HRS`; and `OHRS` (0 hours) on the tab that outlives the
# event (`p5loopd/quit3/0001-0003`, 2026-12-01). Digits are folded the way this game's header OCR
# confuses them (`O` = 0, `I`/`L` = 1) and nothing else is guessed.
_HOUR_DIGITS = str.maketrans({"O": "0", "I": "1", "L": "1", "|": "1"})


def _live_event_hours(frame):
    """The live event's `N HRS` count off the frame, or None when the frame carries none."""
    for line in frame.lines:
        text = norm(line).replace(" ", "")
        if not text.endswith("HRS") or len(text) <= 3:
            continue
        head = text[:-3]
        if not re.fullmatch(r"[0-9OIL|]+", head):
            continue
        try:
            return int(head.translate(_HOUR_DIGITS))
        except ValueError:                                 # a reading no digit fold explains
            return None
    return None


def _live_event_pending(frame, screen):
    """Whether the week's live event is still running on this frame (M-3282 MED-1).

    The `ADVANCE HOUR` button alone is not enough: it is drawn past the right edge of some saved
    frames (`p5loop3` stop_03 reads `ADVANCE HOU`, or nothing at all), so the advance pressed
    ADVANCE WEEK while the event was live and collected the lock. The tab's own headline is the
    wider evidence, and the hours count beside it is what says a live event is over: the tab
    outlives the event and then reads `0 HRS` (`p5loopd/quit3/0003`) — the page that reading is on
    is its own screen, `LIVE_EVENT_PAGE_ENDED`, whose two tab exits are measured (M-3297
    NEW-HIGH-1). So the tab word counts only while the count is unreadable or non-zero, and a
    `0 HRS` reading vetoes it.

    The dialog that says the event is over is not the event: `FREE_AGENCY_ENDED` (and any frame
    reading `FRENZY ENDED`) carries the tab's own headline, so it used to read as live and sent the
    clear looking for the LIVE EVENT tab it was already standing in front of (M-3297 NEW-HIGH-1,
    the third path). It is read as ended here; the caller takes its OK.

    The modal and the lock banner are evidence of their own: the modal only opens over a live
    event, and the banner *is* the event's own notice.
    """
    if screen == "FREE_AGENCY_ENDED" or frame.has("FRENZY ENDED"):
        return False
    if screen == "LIVE_EVENT_FRENZY_MODAL" or frame.has("ADVANCE WEEK LOCKED"):
        return True
    if not (screen in ("LIVE_EVENT_FRENZY", "LIVE_EVENT_PAGE_ENDED") or frame.has("ADVANCE HOUR")
            or any(frame.has(w) for w in LIVE_EVENT_TAB_WORDS)):
        return False
    hours = _live_event_hours(frame)
    return hours is None or hours > 0


# The page an ADVANCE WEEK LOCKED banner was drawn over, from that page's own words. The banner
# covers the page it was raised from, so its words are the only proof of where the pilot stands, and
# a page it cannot read is not named (2026-12-01, audit-c1 M-3297 LOW-8: the reason said "over the
# GAMEDAY page" on every banner, including the 372 measured frames that name no page at all).
# Measured: `MY TEAM RANKINGS` on the GAMEDAY backgrounds (`p5loopd` stop_01-5/0022 and the 367
# frames like it), `NFC SOUTH`/`VIEW STANDINGS` on the STANDINGS ones, `NFL COMBINE` on the LIVE
# EVENT page ones. `TOP PROSPECTS` is on two of the three pages, so it proves nothing.
_LOCKED_PAGE_WORDS = (("MY TEAM RANKINGS", "the GAMEDAY page"),
                      ("NFC SOUTH", "the STANDINGS page"),
                      ("VIEW STANDINGS", "the STANDINGS page"),
                      ("NFL COMBINE", "the LIVE EVENT page"))


def _locked_banner_page(frame):
    """The page a banner was drawn over, or None when the frame's words do not name one."""
    if frame is None:
        return None
    for word, page in _LOCKED_PAGE_WORDS:
        if frame.has(word):
            return page
    return None


def _locked_banner_stop(pilot, frame=None):
    """Hand back at once on `ADVANCE WEEK LOCKED`, instead of pressing keys that do nothing.

    The banner sits over whichever page was up when ADVANCE WEEK was refused, and the only
    measured clear — the LIVE EVENT tab's Escape modal — was measured over the LIVE EVENT page
    only. Over the GAMEDAY page it does nothing: `p5loopd` stop_01-5 and stop_01-6 spent 240 and
    316 `ADVANCE_LOCKED` frames on four Escape holds and four tab presses per look, and never
    left (2026-12-01, audit-c1 M-3270 HIGH-1b). The old code swallowed that stop as well (a bare
    `except Exception`, MED-2), so a written `stop.json` and its alert were thrown away and the
    outer `goto` spun on. Nothing here presses a key: the event has to be ended by hand, and the
    next run finds a week that can advance.

    The page is named only when the frame's own words name it (`_locked_banner_page`), and
    `frame` is the landing the caller stopped on when it has one (M-3297 LOW-8).
    """
    page = _locked_banner_page(frame if frame is not None else pilot.frame)
    over = f"over {page}" if page else "over a page whose own words do not name it"
    pilot.stop(
        f"the ADVANCE WEEK LOCKED banner (ADVANCE_LOCKED) is {over}: the week is "
        "still locked by the live event, and the one measured clear — the LIVE EVENT tab's "
        "Escape modal — opens over the LIVE EVENT page and does nothing here, so no key was "
        "pressed. End the event by hand (LIVE EVENT tab, Escape, SIMULATE TO END OF FRENZY, OK) "
        "and run again", Stuck, info_extra={"needs": "the live event ended by hand"})


def _clear_pending_live_event(pilot, poll=3.0, timeout=LOAD_TIMEOUT):
    """End the week's live event **before** ADVANCE WEEK is pressed (JR, 2026-12-01), or return False.

    Pressing ADVANCE WEEK while a live event is running is what raises `ADVANCE WEEK LOCKED`: the
    banner then sits over the GAMEDAY page, where Escape does nothing (measured: four holds and
    four tab presses, no dialog), so the pilot could only ever loop. JR's rule is the measured one:
    the LIVE EVENT tab, Escape, `SIMULATE TO END OF FRENZY`, then OK — and ADVANCE is free again.

    `_live_event_pending` decides whether the event is live at all. From there Z reaches the LIVE
    EVENT tab in an event week and `goto` re-plans after every press, so the tab is a hop rather
    than a wrong key; a page with no route to it is not a clear, and no key is pressed. A bare
    `Stuck` from that walk is **not** caught any more: the old `except Exception` threw away a
    `stop.json` and its alert (and would have thrown away a `Forbidden`) while the caller pressed
    ADVANCE WEEK on a locked week anyway (M-3282 MED-2). The route is planned first instead.

    The event has ended only when the game says so: `FREE_AGENCY_ENDED` + OK, or a landing frame
    whose own tile reads no live event (LOW-7). A landing that still shows `ADVANCE HOUR` or the
    lock banner is a stop naming the event, never a `True` that sends the caller back to a
    locked week.
    """
    if pilot.screen == "ADVANCE_LOCKED":
        _locked_banner_stop(pilot)
    if not _live_event_pending(pilot.frame, pilot.screen):
        return False
    if pilot.screen != "LIVE_EVENT_FRENZY_MODAL":
        if pilot.screen != "LIVE_EVENT_FRENZY":
            if pilot.plan(pilot.screen, "LIVE_EVENT_FRENZY") is None:
                return False        # no catalogued way there: not a clear, and not one key spent
            pilot.goto("LIVE_EVENT_FRENZY")
        if pilot.screen != "LIVE_EVENT_FRENZY":
            return False
        pilot.goto("LIVE_EVENT_FRENZY_MODAL")
    # The modal opens on ADVANCE TO NEXT HOUR; SIMULATE is the row below it, and confirming without
    # moving there is refused ("highlight ... is 'ADVANCE TO NEXT HOUR', not 'SIMULATE'", p5loopd
    # 2026-12-01). Same one Down the hand clear takes.
    pilot.highlight("SIMULATE")
    pilot.confirm_on("LIVE_EVENT_FRENZY_MODAL", "SIMULATE")
    _, screen = wait_known(pilot, ["FREE_AGENCY_ENDED", "LIVE_EVENT_FRENZY", "LIVE_EVENT_PAGE_ENDED",
                                   "HUB_GAMEDAY", "HUB_WEEKLY"],
                           timeout, poll, what="the end of the live event")
    if screen == "FREE_AGENCY_ENDED":
        pilot.confirm_on("FREE_AGENCY_ENDED", "OK")
        # The hub behind the dialog takes a beat to draw; the rest of the clear gives it the same
        # budget as any other wait instead of one 3 s poll (M-3270 LOW-5). The landing is the LIVE
        # EVENT tab reading `OHRS` — `LIVE_EVENT_PAGE_ENDED`, measured in `p5loopd/week_01-48`
        # (0030 ENDED → 0031) and `stop_03-5` (0025 → 0026) — so it is a landing here, not the live
        # page and not a hand-back (M-3297 NEW-HIGH-1).
        wait_known(pilot, ["LIVE_EVENT_FRENZY", "LIVE_EVENT_PAGE_ENDED", "HUB_GAMEDAY", "HUB_WEEKLY",
                           "HUB_OTHER", "HUB_ROSTER"],
                   timeout, poll, what="the hub after the event")
    if _live_event_pending(pilot.frame, pilot.screen):
        pilot.stop("live event still running after SIMULATE: the screen it came back to still "
                   f"reads the event ({pilot.screen}), so ADVANCE WEEK would be locked — check the "
                   "event by hand before the advance", Stuck)
    return True


def _locked_banner_guard(pilot):
    """A `goto` landing guard for the advance: a banner reached inside the walk is a hand-back.

    The clear only looks for the banner at its own entry. The banner `goto ADVANCE_MENU` meets is
    raised *inside* the walk, by the ADVANCE WEEK press itself, and the walk used to answer it with
    the catalog's `hold esc` exit — four Escape holds over GAMEDAY that clear nothing, then 'goto
    ADVANCE_MENU timed out on ADVANCE_LOCKED' (`replay_locked_in_goto.py`, at both pins; M-3297
    LOW-8). The guard stops the walk on the first look that lands there, so no key is spent on the
    banner at all.
    """
    def guard(frame, screen):
        if screen == "ADVANCE_LOCKED":
            _locked_banner_stop(pilot, frame)
    return guard


def _advance_once(pilot, poll=3.0, timeout=SIM_TIMEOUT):
    """GAMEDAY > ADVANCE WEEK > FORCE ADVANCE (READY TO ADVANCE can't run an all-user league),
    then wait out the sim. The screen the wait ended on is returned."""
    _clear_pending_live_event(pilot)
    pilot.goto("ADVANCE_MENU", landing_guard=_locked_banner_guard(pilot))
    if _force_advance_offered(pilot.frame, pilot.screen):
        # The top item, READY TO ADVANCE, often fails OCR; the border reader then credits its
        # border to FORCE ADVANCE and Space takes READY, which a 32-user league cannot run — the
        # menu just closes and the week never moves (2026-11-10, p2g week 3). Position is
        # reliable: three Ups clamp on the top item, one Down lands on FORCE ADVANCE.
        label = "FORCE ADVANCE"
        pilot.press("up", times=3)
        pilot.press("down")
        pilot.look()
        if not _move_highlight(pilot, label, ["READY TO ADVANCE", "FORCE ADVANCE", "SIM TO MIDSEASON"]):
            pilot.stop("couldn't settle the highlight on FORCE ADVANCE", Stuck)
    elif pilot.frame.has("NEXT WEEK"):
        label = "NEXT WEEK"
        pilot.highlight(label)
    else:
        label = "READY TO ADVANCE"
        pilot.highlight(label)
    pilot.confirm_on("ADVANCE_MENU", label)
    others = [n for n in pilot.screens if n != "ADVANCE_MENU"]
    _, screen = wait_known(pilot, others + ["FORCE_ADVANCE_CONFIRM"], timeout, poll, what=f"the end of {label}")
    if screen == "FORCE_ADVANCE_CONFIRM":
        if not _move_highlight(pilot, "SIM AHEAD", ["SIM AHEAD", "CANCEL"]):
            pilot.stop("couldn't settle the highlight on SIM AHEAD", Stuck)
        pilot.confirm_on("FORCE_ADVANCE_CONFIRM", "SIM AHEAD")
        rest = [n for n in pilot.screens if n != "FORCE_ADVANCE_CONFIRM"]
        _, screen = wait_known(pilot, rest, timeout, poll, what="the end of SIM AHEAD")
    return screen


# The settle before a same-week retry (audit-cp M-3157 R6): the hub and the save are re-read over
# this many polls before the second FORCE ADVANCE is allowed.
RETRY_SETTLE_LOOKS = 2


def _settle_retry(pilot, before, fingerprint, stamp_before, poll):
    """Whether a same-week read still licenses the retry after a short settle (audit-cp M-3157 R6).

    One look right after the Back can catch a hub that has not repainted while the sim is still
    running and the autosave is not written yet. The hub and the save are re-read over
    `RETRY_SETTLE_LOOKS` polls; the answer is:

    * ``"same"`` — every settle look still reads the same week and the save is still the file it
      was before the first Space: the advance really did not run, so retry it once;
    * ``"moved"`` — a settle look names a different point, or the save has moved: the advance ran
      late, so carry on and never press a second FORCE ADVANCE;
    * ``"unreadable"`` — the hub or the save stopped reading: "can't tell", and the caller hands
      back rather than press on OCR alone (audit-cp M-3150).
    """
    for _ in range(RETRY_SETTLE_LOOKS):
        pilot.sleep(poll)
        pilot.look()
        head = read_header(pilot.frame) if pilot.screen in HUBS else None
        if head is None or not _week_distinct(head):
            return "unreadable"
        if not _same_week_read(before, head):
            return "moved"
        try:
            now = fingerprint()
        except Exception:      # noqa: BLE001 - an unreadable save is not proof it did not move
            return "unreadable"
        if now is None:
            return "unreadable"          # `_save_stamp` returns None on OSError (M-3166 N-2)
        if now != stamp_before:
            return "moved"
    return "same"

def _sim_one_week(pilot, poll=3.0, timeout=SIM_TIMEOUT, fingerprint=None):
    """One week's advance, with JR's rule for a FORCE ADVANCE flyout that will not clear.

    JR 2026-11-30 (relayed in M-3116, "choose option (b)"): when the flyout is still up after the
    wait, `wait_known` presses **one Back**, and the week is then read from the hub it reached
    before anything else. The hub shows the same week: the advance did not run, so retry it **once**
    (re-open ADVANCE WEEK, re-pin FORCE ADVANCE, Space). The hub shows the next week: the advance
    ran late, so carry on as a completed advance and **never** press a second FORCE ADVANCE. A Back
    that does not reach a hub, or a retry that stalls again, is the hand-back the wait already makes
    (the pilot's one-recovery-per-screen rule refuses the second Back).

    The before-week is the hub's own read off the frame already in hand (the caller is on a hub), so
    it costs no look; the after-week is the frame the recovery landed on. Both and the branch taken
    ride `pilot.week_recoveries`, and the receipt carries them (M-3112 F7). A frame that is not a
    weekly hub reads no before-week at all — "can't tell", so a Back spent on it hands back rather
    than retry (audit-cp M-3157 N3; the stepped `sim-chunk week` opens on ADVANCE_MENU, whose cards
    can say "WILDCARD" or "WEEK 18").

    `fingerprint` is an optional zero-argument callable for the save's own state (its autosave's
    mtime and size). It is the **second guard** and part of the acceptance, not an extra (M-3137
    N1, audit-cp M-3150/M-3157): a same-week read retries only when the save did not move since
    before the first Space, because a late sim whose hub header has not refreshed reads the same
    week while the save has already advanced. **No fingerprint, a stamp that cannot be read, or a
    hub/save that stops reading is "can't tell" — the advance hands back, never a second press**
    (M-3157 (a), R4). The save and the hub are also re-read over a short settle before the retry
    (R6).
    """
    before = read_header(pilot.frame) if pilot.screen in HUBS else None
    stamp_before = fingerprint() if fingerprint is not None else None
    spent = len(getattr(pilot, "back_recoveries", ()) or ())
    screen = _advance_once(pilot, poll, timeout)
    if len(getattr(pilot, "back_recoveries", ()) or ()) > spent:
        # A Back was spent on this advance (JR M-3116). Read the week off the screen it reached
        # **before** anything else, and record the branch on the receipt before acting on it, so a
        # retry that stalls still leaves the decision written down (M-3112 F7).
        after = read_header(pilot.frame) if screen in HUBS else None
        record = getattr(pilot, "week_recoveries", None)
        if record is None:
            record = pilot.week_recoveries = []
        entry = {"before": before, "after": after, "branch": "handed-back"}
        record.append(entry)
        if screen not in HUBS:
            # JR M-3116: the Back has to reach a weekly hub. Anywhere else (the franchise landing, a
            # menu) proves nothing about the week, so hand back rather than call the advance done
            # (M-3137 N4).
            pilot.stop(f"one Back from ADVANCE_MENU reached {screen}, not a weekly hub, so the advance "
                       f"cannot be read back: handing back", Stuck)
        if after is None:
            # A hub whose header does not read (a dropped digit, HUB_BYE, HUB_OPTIONS/ROSTER/OTHER)
            # cannot say whether the sim ran; hand back with both reads on the receipt (M-3137 N2).
            pilot.stop(f"one Back from ADVANCE_MENU reached {screen}, but its week header does not read, "
                       f"so the advance cannot be read back: handing back", Stuck)
        if not (_week_distinct(before) and _week_distinct(after)):
            # Preseason weeks and offseason stages carry no week number (`read_header`), so two of
            # them can never be told apart: JR M-3116's "can't tell" is a hand-back, never a second
            # FORCE ADVANCE (M-3137 N1/N3).
            pilot.stop(f"one Back from ADVANCE_MENU reached {screen} reading {after}, and the week before "
                       f"the advance read {before}: the two cannot be told apart, so the advance is "
                       f"handed back rather than retried", Stuck)
        retry = _same_week_read(before, after)
        if retry:
            if fingerprint is None or stamp_before is None:
                # The OCR read alone is not proof the advance did not run (M-3150): with no save
                # evidence, or a stamp that cannot be read (R4), the two reads are "can't tell".
                pilot.stop(f"one Back from ADVANCE_MENU reached {screen} reading {after}, the same week "
                           f"as before the advance, but there is no readable save stamp to prove the sim "
                           f"did not run: handing back rather than pressing a second FORCE ADVANCE", Stuck)
            settled = _settle_retry(pilot, before, fingerprint, stamp_before, poll)
            if settled == "unreadable":
                pilot.stop(f"one Back from ADVANCE_MENU reached {screen} reading {after}, the same week "
                           f"as before the advance, but the hub or the save stopped reading: handing back "
                           f"rather than pressing a second FORCE ADVANCE", Stuck)
            retry = settled == "same"
        entry["branch"] = "retried" if retry else "carried-on"
        print(f"[pilot] advance recovery: week before {before} after {after} -> {entry['branch']}",
              flush=True)
        if retry:
            screen = _advance_once(pilot, poll, timeout)
            entry["after_retry"] = read_header(pilot.frame) if screen in HUBS else None
    return screen



DRAFT_SCREENS = ("DRAFT_HUB", "DRAFT_LAUNCH")
DRAFT_SIM_TIMEOUT = 600            # seconds the draft sim runs (JR: the draft only advances by simming it)


def _simulate_draft(pilot, timeout=DRAFT_SIM_TIMEOUT, poll=4.0):
    """Draft week: open the DRAFT tab, start the draft, take SIMULATE DRAFT, and wait for the next
    hub. Simming the draft IS the advance — Madden moves to the recap stop itself, so no ADVANCE
    WEEK is pressed. Project Mu plans its picks at DRAFT without writing them and overrides Madden's
    simulated draft at RECAP_UDFA via `redraft` before UDFA runs (M-3557, TUNING_LEAGUE.md §6)."""
    frame, screen = pilot.look()
    if screen == "DRAFT_HUB":
        # the button OCRs as just START (2026-11-10, p2g), so the catalog anchors it on that word
        pilot.confirm_on("DRAFT_HUB", "START", wait=2.5)
        frame, screen = pilot.look()
    if screen == "DRAFT_LAUNCH":
        # Windows OCR reads the button as SIMULATEDRAFT / SIMULATEDUFT, so it cannot be found by
        # name; it is one Down from the selected START DRAFTING. The border sits between the two
        # stacked options and cannot prove which one owns it, so the label check is skipped and
        # the press is one verified Down (DRAFT_LAUNCH has highlight null for that reason).
        pilot.press("down")
        pilot.confirm_on("DRAFT_LAUNCH", "SIMULATE DRAFT", wait=5.0)
    # the draft runs a minute or two behind a Simulating frame; then the recap hub appears
    others = [n for n in pilot.screens if n not in DRAFT_SCREENS]
    return wait_known(pilot, others, timeout, poll, what="the end of the draft")


def _done(kind, n, head):
    if not head:
        return False                 # an unread hub proves nothing; never compare it (N1)
    if kind == "week":
        # A WEEK header whose digit did not read is unread, not a finished week: comparing None
        # with `n` raised TypeError through `sim_season` (audit-c1 M-4342 N1).
        return (head.get("phase") == "WEEK" and isinstance(head.get("week"), int)
                and head["week"] >= n)
    if kind == "regular-season-end":
        # A PRESEASON or OFFSEASON phase is *before* a regular season, not past the one the run
        # means (audit-c1 M-4391 F1): a run started there sims into the season instead of reporting
        # a complete season with 0 weeks simmed. A postseason round, the Pro Bowl or the Super Bowl
        # is past week 18, so those still end the run.
        return head.get("phase") not in ("WEEK", "PRESEASON", "OFFSEASON", "CUTDOWN")
    # playoffs-end: past the post-season phases (todo: those headers aren't catalogued yet)
    return head.get("phase") != "WEEK" and any(w in (head.get("phase") or "") for w in OFFSEASON_WORDS)


def save_tiles(folder=None):
    """The franchise list's tiles in Madden's order: save files newest first, name minus CAREER-.

    Autosaves are tiles of their own. JR, 2026-11-10: the list is ordered by save recency, so the
    position of a wanted tile is computable from the saves folder."""
    folder = Path(folder) if folder else saves_dir()
    files = [p for p in folder.glob(CAREER_PREFIX + "*") if p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [tile_name(p.name) for p in files]


def tile_index(save, folder=None):
    """The 0-based position of `save`'s tile in the franchise list, or None when it isn't there."""
    try:
        return save_tiles(folder).index(tile_name(save))
    except ValueError:
        return None


_UNREAD = object()       # "this read was not supplied" for the header arguments below (None = unreadable)


def _year_ocr_slip(a, b):
    """True when the **first** reading differs from the second only by the one digit this game's
    header OCR confuses: a `7` on screen read as `1` (`p5loop3`: the hub drew "2027: WEEK 11" and
    Windows OCR read "2021: WEEK 11", which stopped the run as "refusing to sim the wrong save"
    with everything else on the header right, 2026-12-01).

    **The slip is directional** (M-3276 MED-1): only a reading of `1` where the other side has `7`
    counts, because that is the only direction ever measured. Used only as a no-frame fallback
    when neither a frame PNG nor pixel-reread digits are supplied."""
    sa, sb = str(a or ""), str(b or "")
    if len(sa) != len(sb) or sa == sb:
        return False
    diff = [(x, y) for x, y in zip(sa, sb) if x != y]
    return len(diff) == 1 and diff[0] == ("1", "7")


def _reread_header_digits(frame=None, reread_year=None, reread_week=None):
    """Return `(year, week)` from 3x pixel rereads (or explicit overrides)."""
    ry = reread_year if reread_year is not None else (
        header_band.reread_year_digits(frame) if frame is not None else None
    )
    rw = reread_week if reread_week is not None else (
        header_band.reread_week_digits(frame) if frame is not None else None
    )
    return ry, rw


def _week_reread_trusted(disk):
    """True when a pixel week reread may settle a week disagreement against the save's own week.

    **One-digit weeks only** (M-4299/M-4307, re-checked by M-4316 F1). The two-digit reread is the
    measured error itself — `WEEK 11 -> 7` on `P6WINDOW/week_11/0019`, and the corpus's 15 -> 16
    before the hole-count override was removed — so a two-digit disagreement is never settled from
    the band's own pixels: the caller stops and a person looks. The one-digit rescues stay
    (`PSHD 0024` week 9, the week-7/1 pair): on the 3,984-frame header corpus the corrected reread
    has **no confident-wrong one-digit read**, and the F1 harm (a drawn 3 or 9 read as 1 through a
    crop that started inside the glyph) is fixed at the crop, not at this rule.
    """
    try:
        week = int(disk.get("week"))
    except (TypeError, ValueError):
        return False
    return 1 <= week <= 9


def _ocr_week_token(frame):
    """The week token OCR drew on the header line (`1`, `8`, `11`, `II`, the cut `1]`), or None.

    Mirrors `read_header`'s own line scan (`_WEEK_RE`), so the token is the one that produced the
    read: the first line on the frame that carries a `<year> … WEEK <digits>` header. The cut
    `1]` shape is group 2's single digit (`_WEEK_RE`'s class stops at the bracket)."""
    for line in getattr(frame, "lines", []) or []:
        m = _WEEK_RE.search(str(line).upper())
        if m:
            return m.group(2) or None
    return None


def _ocr_week_is_one_glyph(frame):
    """True when OCR's own week text is one glyph (`1`, `8`), never a spaced two-digit week.

    audit-cp M-4514 F1: on a spaced header the band's week cell starts at the OCR WEEK box's right
    edge, so a WEEK box drawn 1.2-1.4x wide starts the cell inside the first digit and the band
    reads only the trailing one (11 -> 1, 15 -> 5, 18 -> 3/8, 10 -> 1). `_reread_settles` alone
    then settled a wrong one-digit save on a proved tile for 51 of 12,666 perturbations. The
    settle is for OCR's dropped or misread **one-digit** token only (all 44 real settles read `1`
    or `8`), so a two-glyph OCR week never settles; it stops for a person."""
    token = _ocr_week_token(frame)
    return bool(token) and len(token) == 1


def _reread_settles(disk, ry, rw):
    """True when the 3x pixel rereads prove the frame is the save's own header on a WEEK disagreement.

    Both rereads must equal the save's own year and week, as M-3707/M-3708 measured them, and the
    week must be **one digit** (`_week_reread_trusted`): a two-digit week is the reread's own
    measured error, so it is never a second signal even when it agrees.
    """
    return bool(
        _week_reread_trusted(disk)
        and ry is not None and rw is not None
        and disk.get("year") is not None and disk.get("week") is not None
        and str(ry) == str(disk["year"]) and rw == disk["week"]
    )


def _year_reread_settles(disk, ry, rw):
    """True when only the **year** disagrees and the pixel year reread proves the save's year.

    The one-digit restriction is about a *week* disagreement (M-4316 F4): a header OCR year slip
    beside a week that already agrees with the save (`p5loop3` 2021/16 for a save at 2027/16) is
    settled by the year reread, exactly as the parent did. A week reread that is present and
    disagrees still refuses — the pixels saw something other than the save's own week."""
    return bool(
        ry is not None and disk.get("year") is not None and str(ry) == str(disk["year"])
        and (rw is None or disk.get("week") is None or rw == disk["week"])
    )


def _headers_agree(head, disk, tile=None, frame=None, reread_week=None, reread_year=None):
    """True when a hub header and a save's own header describe the same point in the same season.

    The `_verify_loaded` rule, in one place: the year must agree when both carry one, and when
    both are a regular-season week so must the week. A non-WEEK phase on either side is left to
    the caller's own read — a postseason hub carries no week, and Madden labels a preseason week
    "2027. WEEK 1" exactly like a regular-season one, so only the save can tell them apart.

    `tile` is the tile the pilot proved it loaded (its own border read on CURRENT FRANCHISES, the
    `loads_franchise` screen). When `tile` is proved and both sides are `WEEK`, any OCR digit
    disagreement is resolved by the general 3x pixel-reread rule (M-3707/M-3708): the year reread
    must equal `disk.year`, and the week reread must equal `disk.week` **when the week is one
    digit**; a **two-digit** week is never settled this way, because that reread is the measured
    error (`_week_reread_trusted`, M-4299/M-4307). Either reread missing or disagreeing refuses.
    When no frame/reread is supplied (synthetic no-PNG callers), `_year_ocr_slip` (`1<-7`)
    remains the fallback behind `tile`."""
    if not head or not disk:
        return True
    both_weeks = head.get("phase") == disk.get("phase") == "WEEK"
    years_match = (head.get("year") is None or disk.get("year") is None
                   or str(head["year"]) == str(disk["year"]))
    weeks_match = (not both_weeks or head.get("week") == disk.get("week"))
    if years_match and weeks_match:
        return True
    if not (tile and both_weeks):
        return False
    has_reread = (frame is not None) or (reread_year is not None) or (reread_week is not None)
    if has_reread:
        ry, rw = _reread_header_digits(frame=frame, reread_year=reread_year, reread_week=reread_week)
        if weeks_match:
            # Only the year disagrees: the week OCR already agrees with the save, so the year
            # reread is the second signal (M-4316 F4). The one-digit week restriction below is
            # about a week disagreement and does not apply here.
            return _year_reread_settles(disk, ry, rw)
        return _reread_settles(disk, ry, rw)
    year_ok = years_match or (
        head.get("year") is not None and disk.get("year") is not None
        and _year_ocr_slip(head["year"], disk["year"])
    )
    week_ok = weeks_match or _year_ocr_slip(head.get("week"), disk.get("week"))
    return bool(year_ok and week_ok)


def _verify_loaded(pilot, save, folder, head=_UNREAD, disk=_UNREAD, doing="sim"):
    """Stop unless the franchise now on screen is the save we meant to load.

    A lost arrow press, a stale border read or a hand on the keyboard can confirm the wrong
    tile: on 2026-11-10 a list walk loaded the previous save (2028 week 1) while the pilot
    believed it had opened CAREER-TUNE-P2C (2026 week 1) and would have simmed that season.
    The hub header carries the year and, in season, the week; the save file carries both, so
    they must agree. Screens without a header (a postseason phase, a loading frame) are left to
    the caller's own header read.

    `head`/`disk` let a caller hand over the two reads it already made (boot-game reads both for
    its own game-week check, and a save read spawns the save reader, so it is never repeated):
    `_UNREAD` means "read it here", an explicit None means "that read failed, so there is nothing
    to compare". `doing` is the verb in the refusal ("sim", "boot", "advance").
    """
    if getattr(pilot, "dry_run", False):
        return None                     # the fake Madden has no save file behind it
    head = read_header(pilot.frame) if head is _UNREAD else head
    if disk is _UNREAD:
        disk = _save_header(_latest_save(Path(folder) / save,
                                         Path(folder) / f"{save}-AUTOSAVE")) if folder else None
    proved = norm(getattr(pilot, "tile_verified_this_run", "") or "")
    tile = tile_name(save)
    named = norm(tile) in (proved, norm(f"{tile}-AUTOSAVE")) and bool(proved)
    if named:
        years_read = bool(head and disk) and head.get("year") is not None and disk.get("year") is not None
        week_read = (bool(head and disk) and head.get("phase") == disk.get("phase") == "WEEK"
                     and head.get("week") is not None and disk.get("week") is not None)
        week_unproven = (bool(head and disk) and head.get("phase") == disk.get("phase") == "WEEK"
                         and (head.get("week") is None or disk.get("week") is None))
        if week_unproven:
            # The header IS a regular-season week header but carries no week digit (a truncated
            # `1]`/`WEEKI]` token whose band read failed, audit-cp M-4316 F3). None used to mean
            # "no header on screen", which `_verify_loaded` accepted against any save; a WEEK
            # header with no week proves nothing, so the run stops and a person looks.
            # JR's 2026-12-11 ruling (audit-c1 M-4474 item 5, M-4477): a **one-digit** band read
            # stays a candidate for the proved-tile one-digit settle. F3's null leaves 23 frames
            # where OCR read 1 for a drawn 7 and the band read 7 correctly; the parent settled
            # them on the same one-digit reread, and refusing them was 23 proved stops over the
            # acceptance. A two-digit week still never settles (M-4299): `_reread_settles` only
            # trusts a save at a one-digit week, and both rereads must equal the save's own.
            frame = getattr(pilot, "frame", None)
            if (frame is not None and head.get("phase") == disk.get("phase") == "WEEK"
                    # OCR's own week text must be one glyph (audit-cp M-4514 F1): a spaced
                    # two-digit week ("WEEK 11", "II", "15", "18", "10") can perturb the band's
                    # cell to read only the trailing digit, and the settle then trusted the band
                    # against a wrong one-digit save. All 44 real settles read a one-glyph token.
                    and _ocr_week_is_one_glyph(frame)):
                ry = header_band.reread_year_digits(frame)
                # The band's own cell can start inside the drawn digit when OCR drew the WEEK box
                # wider than the word (audit-cp M-4514 F1): the ordinary reread then sees only the
                # trailing digit of a spaced two-digit week (11 -> 1) or a wrong one-digit glyph
                # (a drawn 8 read 1). The settle therefore trusts **only** the read measured from
                # the drawn K (`reread_week_digits_measured`, audit-cp M-4538 N1): its None means
                # the cell cannot be located, and the ordinary read must not stand in for it, or
                # the same in-glyph read settles a wrong save (P6REH week_05/0031 at WEEK ×1.2
                # draws 2026 W9, its ordinary reread gives 1, and a 2026/W1 save was accepted).
                # Measured None means no settle: the run stops and a person looks.
                measured = header_band.reread_week_digits_measured(frame)
                drawn_year = header_band.drawn_year(frame)
                if (measured is not None
                        and drawn_year is not None and str(drawn_year) == str(disk.get("year"))
                        and _reread_settles(disk, ry, measured)):
                    print(
                        f"[pilot] trusting disk {disk['year']} WEEK {disk['week']} for a header "
                        f"{head.get('year')} WEEK with no OCR digit, on the proved-tile one-digit "
                        f"band reread (header_band_3x: year={ry}, week={measured}"
                        f", measured from the drawn K)", flush=True,
                    )
                    return None
            dim_note = ""
            ink = header_band.header_ink(getattr(pilot, "frame", None))
            if ink is not None and ink < header_band.INK:
                looks = getattr(pilot, "hub_settle_looks", 1)
                dim_note = (f"; the header stayed dim (max grey {ink} < {header_band.INK}) over "
                            f"{looks} looks: the hub never finished fading in")
            pilot.stop(f"the hub header is {head.get('year')} WEEK with no readable digit, so it "
                       f"cannot prove {save} (holds {disk.get('year')} WEEK {disk.get('week')})"
                       f"{dim_note}: refusing to {doing} a save the header cannot read",
                       Stuck, safety=True)
            return None
        year_diff = years_read and str(head["year"]) != str(disk["year"])
        week_diff = week_read and head["week"] != disk["week"]
        if year_diff or week_diff:
            frame = getattr(pilot, "frame", None)
            if frame is not None:
                # Non-WEEK headers with a frame stay strict (safe direction, M-3714 N3).
                if head.get("phase") == disk.get("phase") == "WEEK":
                    ry, rw = _reread_header_digits(frame=frame)
                    if _reread_settles(disk, ry, rw):
                        print(
                            f"[pilot] trusting disk {disk['year']} WEEK {disk['week']} for OCR read "
                            f"{head.get('year')} WEEK {head.get('week')} "
                            f"(header_band_3x: year={ry}, week={rw})",
                            flush=True,
                        )
                        return None
                    if year_diff and not week_diff and _year_reread_settles(disk, ry, rw):
                        # Only the year differs and the pixels prove the save's year: settle on
                        # the year reread (M-4316 F4). The one-digit restriction is about a week
                        # disagreement, and the week OCR already agrees with the save here.
                        print(
                            f"[pilot] trusting disk {disk['year']} WEEK {disk['week']} for OCR read "
                            f"{head.get('year')} WEEK {head.get('week')} on the pixel year reread "
                            f"(header_band_3x: year={ry}, week={rw})", flush=True,
                        )
                        return None
                    if week_diff and not _week_reread_trusted(disk):
                        print(
                            f"[pilot] refusing the two-digit week {disk['week']} on a pixel reread "
                            f"(header_band_3x: year={ry}, week={rw}): a two-digit reread is not a "
                            f"second signal (M-4299)", flush=True,
                        )
            else:
                year_slip = year_diff and _year_ocr_slip(head["year"], disk["year"])
                week_slip = week_diff and _year_ocr_slip(head["week"], disk["week"])
                if (not year_diff or year_slip) and (not week_diff or week_slip):
                    return None
        if year_diff:
            pilot.stop(f"the loaded franchise is {head.get('year')}, but {save} holds "
                       f"{disk.get('year')}: refusing to {doing} the wrong save", Stuck, safety=True)
        if week_diff:
            pilot.stop(f"the loaded franchise is {head.get('year')} WEEK {head['week']}, but {save} "
                       f"holds {disk.get('year')} WEEK {disk['week']}: refusing to {doing} the wrong "
                       f"save", Stuck, safety=True)
        return None
    if _headers_agree(head, disk):
        return None
    pilot.stop(f"the loaded franchise is {head.get('year')} {head.get('phase')} "
               f"{head.get('week') if head.get('phase') == 'WEEK' else ''}, but {save} holds "
               f"{disk.get('year')} {disk.get('phase')} "
               f"{disk.get('week') if disk.get('phase') == 'WEEK' else ''}: "
               f"refusing to {doing} the wrong save", Stuck, safety=True)


def _verify_loaded_save_first(pilot, save, folder=None, head=_UNREAD, disk=_UNREAD,
                              doing="advance"):
    """The `advance` load check under the save-first rule (T-22, M-5328).

    The tile the pilot confirmed loading is still checked against the named save
    (`_verify_loaded_tile`), and the named save's own header (`disk`) is the authority for the
    stop. The hub header (`head`) is read and returned as evidence (`{"hub_header", "save_header"}`)
    but a missing, unreadable or disagreeing OCR read never stops an advance: the save-first
    before/after file headers and the expected-next-stop verdict are the decision. This deletes
    the 262/285-stop right-save class the OCR header produced; `sim-season` and `boot-game` keep
    `_verify_loaded`.
    """
    if getattr(pilot, "dry_run", False):
        return {"hub_header": None, "save_header": None}
    head = read_header(pilot.frame) if head is _UNREAD else head
    if disk is _UNREAD:
        disk = _save_header(Path(folder) / save) if folder else None
    _verify_loaded_tile(pilot, tile_name(save), doing=doing)
    return {"hub_header": head, "save_header": disk}


def _verify_loaded_tile(pilot, franchise, loaded=_UNREAD, doing="drive"):
    """Stop unless the franchise the pilot itself loaded is the tile `franchise` names (P8-12 F3).

    `--franchise` is the operator's word that a franchise is already open, and Madden's hub draws
    no franchise name, so the flag used to be the only thing a job had: a lost arrow press that
    loaded the neighbouring save was invisible whenever both saves sat on the same year and week
    (CAREER-MU2026 and CAREER-MUBASE at league start are exactly that pair). `loaded_franchise` is
    not the flag: it is set only off a tile the pilot confirmed on CURRENT FRANCHISES, or off a
    stepped session's own record of one, so comparing it with the named tile is a read of what
    actually loaded. A disagreement is a safety stop (`Stuck`, `safety=True` → `stop.json`, exit
    1): the wrong franchise is not "JR has it now", so the run must press nothing more.

    `loaded` lets a caller pass the value it held *before* it wrote the flag into
    `pilot.loaded_franchise`; `_UNREAD` reads the pilot's own record now."""
    named = norm(tile_name(franchise))
    here = norm(loaded if loaded is not _UNREAD else (pilot.loaded_franchise or ""))
    if here and here != named:
        pilot.stop(f"{doing}: the franchise the pilot loaded is {here}, but --franchise names "
                   f"{named}; a load that disagrees with the named franchise is never driven — "
                   f"look at the screen and name the franchise that is really open",
                   Stuck, safety=True)
    return here


def _verify_named_franchise(pilot, save, franchise, head=_UNREAD, disk=_UNREAD, folder=None,
                            loaded=_UNREAD, doing="sim"):
    """P8-12 F3 (JR's ruling, M-1364 §4): the loaded franchise must be the one that was named.

    Two reads stand in for the screen's missing franchise name, and neither of them is the flag:
    the tile the pilot confirmed loading (`_verify_loaded_tile`, which catches the same-week pair
    the hub header cannot separate) and the hub's own year/week against the named save's file
    (`_verify_loaded`). A job calls this only where it has just read the frame and (usually) the
    save, so the verification costs no extra look and at most the save read the caller already
    made.
    """
    _verify_loaded_tile(pilot, franchise, loaded=loaded, doing=doing)
    return _verify_loaded(pilot, save, folder, head=head, disk=disk, doing=doing)


# ------------------------------------------------- a guarded CONTINUE on FRANCHISE_LANDING
# M-1907 option (a), JR's approval 2026-11-17: the landing page's CONTINUE opens the franchise the
# profile played last *without a save write*, which is the only route to a hub that opens as the
# Bills today (a tile load re-applies the save's own user, M-1905 FINDING 2). The press itself is
# `Pilot.continue_refusal`'s two proofs; what follows is this side — the hub, checked.
_CARD_WEEK = re.compile(r"^WEEK\s*(\d+)\s*(?:VS\.?)?\s*(?:@)?\s*([A-Z][A-Z' ]*)$")
_CARD_NAME = re.compile(r"^CAREER-[A-Z0-9_\-]+$")


def landing_card(frame):
    """What FRANCHISE_LANDING's own CONTINUE card names: its save label, week and opponent.

    Measured 2026-11-17 (`data/pilot_runs/tier-t-unblock-coldload2/steps/0004_FRANCHISE_LANDING.json`
    and `tier-t-unblock-session/steps/0006_FRANCHISE_LANDING.json`): the card draws
    `BILLS (2-0) / Joe Brady / CONTINUE / WEEK 3 VS CHARGERS / CAREER-TUNE-BUF26-AUTOSAVE`, i.e. the
    save's own name and the franchise's last game. This reads those two, and nothing else: a field
    it cannot read is None, never a guess. It is evidence for the after-press check, not a guard —
    the guard is `Pilot.continue_proof`.
    """
    card = {"save": None, "week": None, "opponent": None}
    if frame is None:
        return card
    for line in getattr(frame, "lines", ()) or ():
        text = norm(line)
        if card["save"] is None and _CARD_NAME.match(text):
            card["save"] = text
            continue
        match = _CARD_WEEK.match(text)
        if match and card["week"] is None:
            card["week"] = int(match.group(1))
            card["opponent"] = norm(match.group(2)) or None
    return card


def verify_continued(pilot, save, folder=None, card=None, head=_UNREAD, disk=_UNREAD):
    """Stop unless CONTINUE opened the franchise this session meant (M-1907 option (a)).

    The press is only allowed when the target is provable (`Pilot.continue_refusal`); this is the
    other half — what the hub says afterwards, read on the frame the step already has. The hub
    draws no franchise name (`_verify_loaded_tile`), so the check is the reads that exist:

    * the hub header must read at all (a year and a phase, or a week) — a header-less hub is no
      proof that the right league opened, so it is a stop rather than a pass;
    * it must agree with the save's own header (`_headers_agree`) — a different week or season is
      a **stop** (`Stuck`, `safety=True`), because simming a wrong league is the one thing this
      guard exists to prevent;
    * when the landing card named a week and an opponent, the hub must show that week in its header
      and that opponent on the frame: the card's last-loaded labels are the card's own claim, and
      the hub is where it is either true or not.

    Returns the hub header it checked. An unreadable save header is left to `_verify_loaded`'s own
    rule (there is nothing to compare), which every caller of this also runs.
    """
    head = read_header(pilot.frame) if head is _UNREAD else head
    if head is None:
        pilot.stop(f"CONTINUE resumed a franchise, but the hub header names no week or phase, so "
                   f"{save} is not proven to be the league on screen: refusing to drive it",
                   Stuck, safety=True)
    if disk is _UNREAD:
        disk = None
        if folder:
            base = Path(folder)
            latest = _latest_save(base / str(save), base / f"{save}-AUTOSAVE")
            if latest.is_file():          # no file, nothing to read: `_verify_loaded`'s own rule
                disk = _save_header(latest)
    if disk is not None and not _headers_agree(head, disk):
        pilot.stop(f"CONTINUE resumed {head.get('year')} {head.get('phase')} "
                   f"{head.get('week') if head.get('phase') == 'WEEK' else ''}, but {save} holds "
                   f"{disk.get('year')} {disk.get('phase')} "
                   f"{disk.get('week') if disk.get('phase') == 'WEEK' else ''}: refusing to sim "
                   f"the wrong save", Stuck, safety=True)
    card = card or {}
    if card.get("week") is not None and head.get("week") != card["week"]:
        pilot.stop(f"CONTINUE resumed a hub reading {head.get('year')} {head.get('phase')} "
                   f"{head.get('week') if head.get('phase') == 'WEEK' else ''}, but the landing "
                   f"card named WEEK {card['week']}: the league on screen is not the one the card "
                   f"offered", Stuck, safety=True)
    opponent = card.get("opponent")
    if opponent and not pilot.frame.has(opponent):
        pilot.stop(f"CONTINUE resumed a hub that does not show {opponent}, the opponent the "
                   f"landing card named for WEEK {card.get('week')}: the league on screen is not "
                   f"the one the card offered", Stuck, safety=True)
    return head


def _franchise_verification(asserted, head, disk):
    """Return `(verified, missing)` for an in-place run using N2 semantics.

    Verified only when all three checks are readable and agreed: persisted confirmed tile
    (`asserted`), hub header (`head`), and save header (`disk`). Unreadable items are listed
    in `missing` (`tile`, `hub_header`, `save_header`).
    """
    missing = []
    if not asserted:
        missing.append("tile")
    if head is None:
        missing.append("hub_header")
    if disk is None:
        missing.append("save_header")
    return (not missing) and _headers_agree(head, disk), missing


def _tile_fold(text):
    """A tile name with OCR's look-alike glyphs folded (M-1349 F4, the M-1331 trap).

    The franchise list OCRs a trailing digit badly: `TUNE-NF1` reads `TUNE-NFI` (and `L`, `|`, `!`
    are the same glyph), `0` reads `O`, `5` `S`, `8` `B`. The week header already folds this way
    (`read_header`, about `jobs.py:245` — that is how `WEEK I` reads as week 1), so tile matching
    does too. A folded match is only trusted when exactly one save in the folder folds to it.
    """
    return norm(str(text or "")).translate(GLYPH_FOLDS)


# The one **letter** pair Windows OCR swaps in a tile name (M-3085). `_tile_fold` above folds the
# digit/letter pairs; this one is measured, not guessed: `CAREER-TUNE-DSBV` read `TUNE-DSW` on every
# frame of a whole season. `W` folds to `V`, so a read and a save name are compared through it.
_LETTER_FOLDS = str.maketrans({"W": "V"})


def _tile_fold_letters(text):
    """A tile name with both measured folds applied (the digit/letter pairs and `W`→`V`)."""
    return _tile_fold(text).translate(_LETTER_FOLDS)


def _ocr_slips(read, name, limit=1):
    """The OCR slips between a reading and a save's tile name, capped above `limit`.

    One slip is one glyph dropped or added, or one glyph read as its look-alike; the folds above
    are free. Capped so a name that is far off costs one row, not the whole matrix.
    """
    a, b = _tile_fold_letters(read), _tile_fold_letters(name)
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            row.append(min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + (ca != cb)))
        if min(row) > limit:
            return limit + 1
        previous = row
    return previous[-1]


# The shortest tile reading a one-slip resolution will accept: `TUNE-` plus three characters. A
# shorter word is a tile name OCR cut off, not a misread name (M-3107 HIGH-1).
_TILE_SLIP_MIN = len("TUNE-") + 3

# The slip shapes that make a save a **candidate** for a reading: any one slip, in either direction,
# after the folds (audit-c1 N-5, M-3160). A glyph **missing at the end** of the read is still never
# an answer: it is indistinguishable from a name OCR cut short (`TUNE-DSBV` read `TUNE-DSB`,
# `TUNE-DSBT-AUTOSAVE` read `TUNE-DSBT-`), and resolving it would press Space on a different tile
# (M-3107 HIGH-1). A glyph missing **inside** the name is the measured M-3085 slip (`TUNE-DSW` for
# `TUNE-DSBV`) and is the only shape that is an **answer** (M-3133 N-1). Every other one-slip fit —
# a look-alike substitution, a spurious glyph inside, an end-cut, or a live save that matches only
# through the W→V fold — is a candidate: it can make a read fit two saves and so refuse it, but it
# never resolves one. The candidate test is the folded one-slip distance itself, so a live save one
# free fold away (`TUNE-DSV` for a read of `TUNE-DSW`) counts too, and a neighbour one inner drop
# away can no longer resolve alone (audit-c1 M-3151 N-5, M-3160).


def _ocr_slip_shape(read, name):
    """The shape of the single slip between `read` and `name`, or None when there is not one.

    One of `"sub"` (one glyph read as another), `"drop-inner"` (one glyph of the name not read,
    inside it) or `"add-inner"` (one glyph read that the name does not have, inside the read);
    `"same"` when the two are equal through the folds. A glyph dropped or added at the **end** is
    None on purpose: that is what a truncated tile name looks like (M-3107 HIGH-1).
    """
    a, b = _tile_fold_letters(read), _tile_fold_letters(name)
    if _ocr_slips(read, name) > 1:
        return None
    if a == b:
        return "same"
    # A glyph missing or added at either **end** is a cut, not a slip (M-3133 N-2). The loops below
    # take the first position that matches, so `TUNE-NFAA` for `TUNE-NFA` used to read as an
    # "add-inner" slip and resolved the base tile under the autosave. Check the ends first.
    if a[:-1] == b or b[:-1] == a:
        return None
    if len(a) == len(b):
        return "sub" if sum(1 for x, y in zip(a, b) if x != y) == 1 else None
    if len(b) == len(a) + 1:
        for j in range(len(b)):
            if b[:j] + b[j + 1:] == a:
                return "drop-inner" if j < len(b) - 1 else None
        return None
    if len(a) == len(b) + 1:
        for j in range(len(a)):
            if a[:j] + a[j + 1:] == b:
                return "add-inner" if j < len(a) - 1 else None
        return None
    return None


def _read_elsewhere(frame, name, box):
    """True when `name` reads on this frame at a box other than `box` (its own tile)."""
    found = frame.find(name)
    if found is None:
        return False
    if box is None:
        return True                  # no box for the read: nothing proves it is not its own tile
    return abs(found[0] - box[0]) > 4 or abs(found[1] - box[1]) > 4


def _tile_resolved(frame, order, read):
    """The one save whose tile `read` can only be, or None (M-3085).

    A tile name OCRs a glyph wrong, and unlike a digit read as a letter a **dropped** glyph cannot
    be folded back: `CAREER-TUNE-DSBV` read `TUNE-DSW` (the `B` never read, the `V` read as `W`) on
    every frame of a season, so `_walk_to_tile` never matched the highlighted border.

    A reading that no save answers to exactly, or through `_tile_fold`, is compared with the
    folder's saves and trusted only when **exactly one** is one slip away (`_ocr_slip_shape`) and no
    other save reads its own name on this frame — the neighbouring `TUNE-DSB` was on screen and read
    correctly, so it cannot also be the bordered tile. No candidate, or two, is None: the walk then
    refuses as it did before, rather than guessing a franchise to load.

    The slip has to be a misread, not a cut (M-3107 HIGH-1): a reading that ends in `-`, is shorter
    than `TUNE-` plus three characters, or is a strict prefix of a save's name is a tile name OCR
    truncated — `TUNE-DSB` under the border while the folder holds `TUNE-DSBV`, `TUNE-DSBT-` on an
    autosave whose base tile is off screen — and it never resolves to that save. Nor does a glyph
    missing at the end of the read (`_ocr_slip_shape`): only a slip inside the name is a misread.
    And only the **inner drop** is an accepted answer (M-3133 N-1): a substitution or an added glyph
    makes a save a candidate (so a reading that fits two still refuses), but never resolves one,
    because the measured look-alikes are already free through the folds and anything left is more
    likely a real, different tile.
    """
    want = norm(read)
    if not want:
        return None
    if any(want == norm(name) or _tile_fold(read) == _tile_fold(name) for name in order):
        return None                 # the read is a save's own name: it is that tile, not another
    if want.endswith("-") or len(want) < _TILE_SLIP_MIN:
        return None                 # a tile name OCR cut short, not a misread name
    if any(norm(name) != want and norm(name).startswith(want) for name in order):
        return None                 # a strict prefix of a save: the name OCR cut short
    box = frame.find(read)
    near = [name for name in order if _ocr_slips(read, name) <= 1]
    near = [name for name in near if not _read_elsewhere(frame, name, box)]
    if len(near) != 1:
        return None
    # Only the measured shape is an **answer** (M-3133 N-1): a glyph dropped *inside* the name,
    # after the digit and W→V folds. A substitution or an added glyph that survives those folds has
    # never been measured as an OCR error, so a reading one unmeasured letter from a save is far
    # more likely a real, different tile — a stale `TUNE-DSBX` under the border with `TUNE-DSBV` in
    # the folder, `TUNE-NF2` with `TUNE-NF1`. Those shapes stay **candidates** so the "exactly one
    # fits" proof is as strong as before (a substitution can still make a second candidate and
    # refuse the read); they just never resolve one.
    return near[0] if _ocr_slip_shape(read, near[0]) == "drop-inner" else None


def _walk_to_tile(pilot, tile, folder):
    """Put the CURRENT FRANCHISES border on `tile`; True when it is there.

    The list opens wherever it was last left. Madden orders the tiles by the save's own date, so
    the saves folder is only a bound and the border is the truth. A page shows more than three
    tiles, so it moves three presses at a time and looks for the tile anywhere in the frame —
    one press per look swept 170 saves at about a second a press (JR, 2026-11-10, a p2g run that
    looked hung) — then steps onto the tile's border one at a time. A press that leaves the
    border where it was is an edge of the list, and it then goes the other way; coming back to a
    tile this direction already passed means the list wrapped, so the tile is not on it.

    A trailing-digit tile whose OCR reads `I`/`L`/`O`/`S`/`B` is matched through `_tile_fold`, and
    the approach keeps pressing one tile at a time while the tile is in the frame (measured
    M-1340: one press moves one tile; the old approach gave up after one press with the tile
    visible, M-1349 F4). A tile name OCR reads one glyph short (`TUNE-DSBV` → `TUNE-DSW`) is
    matched through `_tile_resolved`, which trusts a save only when exactly one fits and no other
    save reads its own name on the frame (M-3085); the proof is recorded on the pilot so the
    confirm's read-back accepts the same reading. `find_tile` knows the same proof, so a tile that
    reads short is stepped onto from wherever the border starts, not only when it is already
    bordered (M-3107 MED-1). The proof is made on the frame in front of the pilot, never carried in
    from an earlier frame (M-3107 LOW-1): the aliases are cleared as the walk starts.
    """
    pilot.tile_aliases.clear()          # a proof is this frame's, not the Pilot's life (M-3107 LOW-1)
    order = save_tiles(folder)
    folded = _tile_fold(tile)
    folded_unique = sum(1 for name in order if _tile_fold(name) == folded) == 1
    bound = max(len(order), 60) + 3
    stride = 3

    def labels():
        # The folder's saves plus whatever the frame reads as a name: a list built before a save
        # was moved or archived shows tiles that are no longer files, and the border has to stay
        # readable all the same (2026-11-10: the border read went blind after 166 saves moved).
        # One predicate for both: the list's own chrome (title, footer, create button) is never a
        # candidate, or a walk would read the highlight against words that cannot be bordered.
        seen = set(order)
        seen.update(w["text"].strip() for w in pilot.frame.words if _tile_shaped(w["text"]))
        return sorted(seen)

    def find_tile():
        """The box of `tile` on this frame: exact, else the one folded spelling when unambiguous,
        else the one tile-shaped word `_tile_resolved` proves is `tile` (M-3107 MED-1)."""
        box = pilot.frame.find(tile)
        if box is not None:
            return box
        if folded_unique:
            for word in pilot.frame.words:
                if _tile_fold(word.get("text")) == folded:
                    return word.get("box")
        proved = [word for word in pilot.frame.words
                  if _tile_shaped(word.get("text"))
                  and _tile_resolved(pilot.frame, order, str(word.get("text") or "").strip()) == tile]
        return proved[0].get("box") if len(proved) == 1 else None

    def on_target():
        here = pilot.highlighted(labels=labels())
        if here is None:
            return False
        if here == tile:
            return True
        if folded_unique and _tile_fold(here) == folded:
            return True
        # A tile name OCR read one glyph short or as its look-alike is proved here and recorded,
        # so `highlighted` returns the tile from then on (M-3085).
        if _tile_resolved(pilot.frame, order, here) == tile:
            pilot.tile_alias(tile, here)
            return True
        return False

    def current():
        return pilot.highlighted(labels=labels())

    def approach():
        """From the bordered tile, step toward the visible `tile` until it is bordered."""
        last = None
        for _ in range(stride + 4):
            if on_target():
                return True
            there = find_tile()
            if there is None:
                return False
            here = current()
            box = pilot.frame.find(here) if here else None
            if box is None:
                if last is None:
                    pilot.look()
                    continue            # a blind border read is not the end of the walk
                dx = last
            else:
                dx = there[0] - box[0]
                last = dx
            if abs(dx) < 20:            # same x: the frame says nothing about the direction
                pilot.look()
                continue
            pilot.press("right" if dx > 0 else "left")
            pilot.look()
        return on_target()

    if on_target():
        return True
    here, there = current(), find_tile()
    if there is not None and approach():
        return True                 # on this page already: step onto it, no galloping
    directions = ("left", "right") if here and there and there[0] < pilot.frame.find(here)[0] \
        else ("right", "left")
    for key in directions:
        seen, prev = set(), current()
        for _ in range(bound // stride + 2):
            pilot.press(key, times=stride)
            pilot.look()
            now = current()
            if on_target():
                return True             # the gallop landed on it: no box for it is needed (M-3107)
            if find_tile() is not None and approach():
                return True
            if now is None:
                continue
            if now == prev:
                break                   # the border can't move this way: an edge of the list
            if now in seen:
                return False            # wrapped the whole list: the tile is not on it
            seen.add(now)
            prev = now
    return on_target()


MAIN_MENU_SCREENS = ("MAIN_MENU", "MAIN_MENU_RAIL", "TITLE_SCREEN")
# The vanilla main menu's mode-rail/header words. `_leave_to_main_menu` uses them to tell the main
# menu from the Franchise landing page when it is backing out (a navigation read only). They are
# **not** a modded/vanilla discriminator on FRANCHISE_LANDING: the real modded landing carries all
# four in its own header and tagline (audit-cp M-3067 HIGH-1).
MAIN_MENU_WORDS = ("AUTHENTIC", "PERSONA ENGINE", "ONLINE LEAGUES", "TEAM PASS")
LIST_WORDS = frozenset({"CURRENT", "FRANCHISES", "CREATE", "NEW", "LEAGUE", "LEAGUES", "ACCEPT", "DELETE",
                        "BACK", "NEXT", "SELECT", "TIMES", "AM", "PM", "O"})    # CURRENT FRANCHISES' own words
GLYPH_FOLDS = str.maketrans({"1": "I", "L": "I", "|": "I", "!": "I", "0": "O", "5": "S", "8": "B"})


def _leave_to_main_menu(pilot, max_backs=3):
    """Back out of the franchise screens to the main menu; the last screen looked at is returned.

    CURRENT FRANCHISES only rebuilds on a fresh entry from the main menu: a clone made while the
    list was open stays missing after one Back and a re-entry from the Franchise landing page
    (JR, 2026-11-10). Bounded, and a screen that Back won't leave is returned rather than guessed
    at, so the caller's goto fails with a screenshot instead of pressing blind. One more Back on
    the main menu opens EXIT MADDEN?; that dialog is dismissed (NO is its default), never
    confirmed."""
    for _ in range(max_backs):
        _, screen = pilot.look()
        # the main menu draws the Franchise cards behind its rail, so it reads as the landing
        # page; the rail's own words are the only thing that tells them apart
        if screen in MAIN_MENU_SCREENS or any(pilot.frame.has(w) for w in MAIN_MENU_WORDS):
            return screen
        if screen == "EXIT_MADDEN":
            pilot.press(pilot.key_name("select"), _confirm=True)
            continue
        pilot.press("back")
    return pilot.look()[1]


def _tile_shaped(text):
    """A CURRENT FRANCHISES word that could be a save tile's name (not the list's own words).

    The list draws its own chrome around the tiles: the `CURRENT FRANCHISES` title, the
    `ACCEPT DELETE BACK` footer and the create button. Windows OCR reads the footer as three words
    (so `BACK` is in `LIST_WORDS`) and the create button however it likes — a captured live frame
    reads it `CREATENPWLEAGUE` — so every form of "create a league/franchise" is chrome too. Left
    out, the footer made `_sole_tile_load` treat a real frame's `BACK` as a stray tile and silently
    fall back to the walk on every run (audit M-1164 F1)."""
    text = str(text or "").strip()
    if not (3 <= len(text) <= 40):
        return False
    if not any(c.isalpha() for c in text) or "/" in text or ":" in text:
        return False
    t = norm(text)
    if t in LIST_WORDS or t in LIST_PHRASES or t.replace(" ", "") in LIST_COMPACT:
        return False
    if "CREATE" in t and ("LEAGUE" in t or "FRANCHISE" in t):
        return False            # the create button in any OCR spelling
    return True


# Glyph-confusable groups for sole-save OCR aliasing (M-3620 F5, M-3622):
# 5<->6<->S, 0<->O, 1<->I/L/|/!, 8<->B, 2<->Z.
_SOLE_CONFUSABLE_GROUPS = (
    frozenset({"5", "6", "S"}),
    frozenset({"0", "O"}),
    frozenset({"1", "I", "L", "|", "!"}),
    frozenset({"8", "B"}),
    frozenset({"2", "Z"}),
)


def _glyph_confusable(a, b):
    return any(a in grp and b in grp for grp in _SOLE_CONFUSABLE_GROUPS)


def _parked_save_tiles(folder):
    """Normalized tile names (without CAREER- / -AUTOSAVE) of every parked save under `folder`."""
    tiles = set()
    root = park_root(folder)
    if not root.is_dir():
        return tiles
    for park_dir in root.iterdir():
        if not park_dir.is_dir():
            continue
        manifest_path = park_dir / PARK_MANIFEST
        if manifest_path.is_file() and _unrestored(park_dir):
            try:
                manifest = json.loads(manifest_path.read_text())
                for entry in manifest.get("entries") or []:
                    name = entry.get("name") if isinstance(entry, dict) else str(entry)
                    n = norm(name)
                    if n.startswith(CAREER_PREFIX):
                        t = n[len(CAREER_PREFIX):]
                        if t.endswith("-AUTOSAVE"):
                            t = t[:-len("-AUTOSAVE")]
                        tiles.add(t)
            except (OSError, ValueError):
                pass
        for p in park_dir.iterdir():
            n = norm(p.name)
            if n.startswith(CAREER_PREFIX):
                t = n[len(CAREER_PREFIX):]
                if t.endswith("-AUTOSAVE"):
                    t = t[:-len("-AUTOSAVE")]
                tiles.add(t)
    return tiles


def _sole_alias_ok(sole, tile, folder):
    """True only when `sole` is a bounded (<=2 glyph-confusable) OCR misread of `tile` and not another save."""
    a, b = norm(sole), norm(tile)
    if a == b:
        return True
    if a in _parked_save_tiles(folder):
        return False
    if len(a) != len(b):
        return False
    diffs = [(ca, cb) for ca, cb in zip(a, b) if ca != cb]
    if len(diffs) > 2:
        return False
    return all(_glyph_confusable(ca, cb) for ca, cb in diffs)


def _sole_tile_load(pilot, tile, folder):
    """Confirm the target tile directly when the saves folder holds only it (`--park-saves`).

    With every other save parked there is nothing to search for, so the walk's sweep is skipped —
    but the name is still read, because the OCR read is the safety net, not the search. Exactly two
    names may be on the frame: the target and its autosave (Madden lists an autosave as a tile of
    its own); the border must read on the target before Space. Anything unexpected — another save
    still on disk, a tile the park did not leave behind, an unreadable border — returns None, and
    the caller falls back to `_walk_to_tile`, which is the behaviour without the park."""
    pilot.tile_aliases.clear()
    disk_tiles = save_tiles(folder)
    allowed = {norm(tile), norm(tile + "-AUTOSAVE")}
    folded_allowed = {_tile_fold(t) for t in allowed}
    if any(norm(t) not in allowed for t in disk_tiles):
        return None                         # more than the target on disk: the walk's job
    has_disk_autosave = norm(tile + "-AUTOSAVE") in {norm(t) for t in disk_tiles}
    frame_tiles = [str(w.get("text") or "").strip() for w in pilot.frame.words
                   if _tile_shaped(w.get("text"))]
    autosave_words = [t for t in frame_tiles if norm(t).endswith("-AUTOSAVE")]
    main_words = [t for t in frame_tiles if not norm(t).endswith("-AUTOSAVE")]
    if autosave_words and not has_disk_autosave:
        return None                         # autosave tile on screen with no autosave on disk
    if len({norm(t) for t in main_words}) > 1 or len({norm(t) for t in autosave_words}) > 1:
        return None                         # multiple distinct tiles on screen: stale tile
    sole = main_words[0] if len(main_words) == 1 else None
    if autosave_words:
        auto_base = norm(autosave_words[0][:-len("-AUTOSAVE")])
        expected_bases = {norm(tile), _tile_fold(tile)}
        if sole:
            expected_bases.add(norm(sole))
        if auto_base not in expected_bases and _tile_fold(auto_base) not in expected_bases:
            return None                     # autosave belongs to a different tile
    if sole and norm(sole) not in allowed:
        if norm(sole) in _parked_save_tiles(folder):
            return None
        if _tile_fold(sole) not in folded_allowed:
            if not _sole_alias_ok(sole, tile, folder):
                return None
            print(f"[pilot] trusting sole save {tile} for OCR read {sole}", flush=True)
            pilot.tile_alias(tile, sole)

    def labels():
        # The park leaves one save, so a folded or sole-tile reading can only be that tile.
        out = [tile, tile + "-AUTOSAVE"]
        for word in pilot.frame.words:
            txt = str(word.get("text") or "").strip()
            if _tile_shaped(txt) and txt not in out:
                out.append(txt)
        return out

    def on_target():
        here = pilot.highlighted(labels=labels())
        return here is not None and _tile_fold(here) == _tile_fold(tile)

    for _ in range(3):
        if on_target():
            return True
        here = pilot.highlighted(labels=labels())
        box = pilot.frame.find(here) if here else None
        there = pilot.frame.find(tile)
        if there is None:
            for word in pilot.frame.words:          # a folded or aliased read of the tile
                txt = str(word.get("text") or "").strip()
                if _tile_fold(txt) == _tile_fold(tile) or (sole and norm(txt) == norm(sole)):
                    there = word.get("box")
                    break
        if not (there and box) or abs(there[0] - box[0]) < 20:
            return None
        pilot.press("right" if there[0] > box[0] else "left")
        pilot.look()
    return on_target()


# What a confirmed tile's Space leaves on screen when the load really started (M-4891).
LOAD_START_SCREENS = ("PROGRESSION_WARNING", "FRANCHISE_PATCHING_SUCCESS", *HUBS)


def _await_load_start(pilot, tile, timeout=60, poll=1.0):
    """The frame right after the tile's Space, and the load's own proof that it started (M-4891).

    A confirmed tile draws PROGRESSION_WARNING, FRANCHISE_PATCHING_SUCCESS or a hub, through loading
    UNKNOWN frames. `FRANCHISE_LANDING` is the opposite evidence: a load never falls back to the page
    it was started from, and one Back there opens EXIT MADDEN? (measured 2026-12-14: the tile's
    Space returned `load_fell_back_landing_0012`, one look later `load_exit_madden_0013`). One
    `FRANCHISE_LIST` look is tolerated as a lagging capture; a second is the same answer.

    The menu screens come back as they are, never pressed on and never waited out: the caller stops
    naming what it saw instead of the old 60 s wait, and there is no automatic retry (audit-cp
    M-4892 — the source of the 2026-12-14 key that moved those screens is not known yet). The keys
    the run sent are in `keys.jsonl` (`Pilot._log_key`), so a key at that moment that is not in it
    came from outside the pilot.
    """
    end = pilot.clock() + timeout
    lists = 0
    with patience(pilot, timeout + 10 * poll, poll), _recovering(pilot):
        while True:
            frame, screen = pilot.look()
            if screen in LOAD_START_SCREENS or screen == "FRANCHISE_LANDING":
                return frame, screen
            if screen == "FRANCHISE_LIST":
                lists += 1
                if lists >= 2:
                    return frame, screen
            if pilot.clock() >= end:
                pilot.stop(f"waited {timeout}s for the {tile} tile's load to start, still on "
                           f"{screen}", Stuck)
            _idle(pilot, poll)


def _settle_hub_look(pilot, looks=HUB_SETTLE_LOOKS, poll=HUB_SETTLE_POLL):
    """Re-look a hub header caught mid fade-in (dim) a bounded number of times, pressing no key.

    While the header is unproven (`_week_header_unread`) **and** the frame's header line is dim
    (`header_band.header_dim`), wait `poll` and look again, up to `looks` re-looks. Stop re-looking
    as soon as the header is proved, the frame is bright but unreadable (R1-b refusal unchanged),
    the look leaves `HUBS`, or the bound runs out. Returns the last frame; records the total looks
    on `pilot.hub_settle_looks` so `_verify_loaded`'s unproven stop can say the hub never settled."""
    relooks = 0
    while looks > relooks:
        frame = getattr(pilot, "frame", None)
        head = read_header(frame)
        if not _week_header_unread(head) or not header_band.header_dim(frame):
            break
        _idle(pilot, poll)
        looked = pilot.look()
        if isinstance(looked, (tuple, list)) and looked:
            frame, screen = looked[0], (looked[1] if len(looked) > 1 else None)
        else:
            frame, screen = looked, getattr(pilot, "screen", None)
        if frame is not None:
            try:
                pilot.frame = frame
            except Exception:  # noqa: BLE001 - a stand-in pilot may not allow assignment
                pass
        relooks += 1
        if screen is not None and screen not in HUBS:
            break
    try:
        pilot.hub_settle_looks = relooks + 1
    except Exception:  # noqa: BLE001 - a stand-in pilot may be frozen
        pass
    return getattr(pilot, "frame", None)


def _load_franchise(pilot, tile, save=None, folder=None, solo=False, save_first=False):
    """Load `tile` and return whether the one-tile read (`_sole_tile_load`) found it.

    `solo` asks for the park's one-tile load; the returned flag is what actually happened, not
    whether it was asked for: `False` means the frame did not add up and the walk found the tile
    instead (audit M-1164 F1 — boot-game used to record `"solo": True` whenever a park had run).
    Callers that do not care ignore it."""
    # Title -> main menu and the franchise load are long UNKNOWN splashes offline; goto's default
    # 20-look UNKNOWN limit (about 40 s) is too short for them.
    frame, screen = pilot.look()
    for _ in range(8):                       # the mode rail may be on Ultimate Team or another mode
        if screen != "MAIN_MENU_RAIL":
            break
        pilot.press("down")
        frame, screen = pilot.look()
    if screen not in MAIN_MENU_SCREENS:
        with patience(pilot, 180, 1.0):
            pilot.goto("FRANCHISE_LIST")
    # Always come in from the main menu: Madden builds CURRENT FRANCHISES when the screen opens
    # from there, and a list that was already up keeps tiles for saves no longer on disk — a
    # clone is missing, an archived save still shows (JR, 2026-11-10). One round trip per load.
    _leave_to_main_menu(pilot)
    with patience(pilot, 180, 1.0):
        pilot.goto("FRANCHISE_LIST", timeout=180)
    found = _sole_tile_load(pilot, tile, folder) if solo else None
    solo_used = found is not None
    if found is None:
        found = _walk_to_tile(pilot, tile, folder)
    if not found:
        pilot.stop(f"couldn't find the {tile} tile in CURRENT FRANCHISES", Stuck)
    pilot.confirm_on("FRANCHISE_LIST", tile)
    # The tile proof made *here*, in this run: the pilot record `loaded_franchise` can also be a
    # previous run's, and `_verify_loaded` trusts this one as the identity (2026-12-01).
    pilot.tile_verified_this_run = norm(tile)
    # the dialog may take a moment; CURRENT FRANCHISES stays behind it and behind the loading frames
    _, screen = _await_load_start(pilot, tile)
    if screen in ("FRANCHISE_LANDING", "FRANCHISE_LIST"):
        # M-4891 / audit-cp M-4892: a load never lands back on the page it was started from, so the
        # tile's Space did not start one. Stop with that reason at once — the old 60 s wait drifted
        # onto EXIT MADDEN? — and press nothing: one Back on FRANCHISE_LANDING opens EXIT MADDEN?.
        sent = len(getattr(pilot, "key_log", ()) or ())
        pilot.stop(f"the {tile} tile's Space did not start a load: {screen} is back on screen right "
                   f"after the confirm (a load never returns there, and one Back on FRANCHISE_LANDING "
                   f"opens EXIT MADDEN?). Nothing more is pressed: the {sent} key(s) this pilot sent "
                   f"are in keys.jsonl and in the step log, so a key there that is not listed came "
                   f"from outside the pilot", Stuck)
    if screen == "PROGRESSION_WARNING":
        pilot.highlight("PROCEED WITHOUT PROGRESSION")
        pilot.confirm_on("PROGRESSION_WARNING", "PROCEED WITHOUT PROGRESSION")
        _, screen = wait_known(pilot, ["FRANCHISE_PATCHING_SUCCESS", *HUBS], LOAD_TIMEOUT)
    if screen == "FRANCHISE_PATCHING_SUCCESS":
        # A clone made before build 3487906 raises this after the progression warning (or on its
        # own when the warning does not come): one unlabelled SELECT, so one dismiss. Measured
        # 2026-11-20, `data/pilot_runs/2026-11-20_083743_sim-season` steps 0012-0046 — 35 looks on
        # the modal, 120 s, then a hand-back because the catalog did not know the frame (M-2376,
        # M-2382). The patched baseline (D40) was hand-patched once and never raises it again.
        pilot.dismiss()
        wait_known(pilot, list(HUBS), LOAD_TIMEOUT)
    if save:
        _settle_hub_look(pilot)
        save_folder = Path(folder) if folder else saves_dir()
        # The tile loads the named save, not a run-ahead autosave: verify the hub against the
        # named save's own header, never `_latest_save` (M-3316 LOW-10). `advance` is save-first
        # (T-22): its tile identity is checked and the hub header is evidence only, never a stop.
        if save_first:
            _verify_loaded_save_first(pilot, save, save_folder,
                                      disk=_save_header(save_folder / save))
        else:
            _verify_loaded(pilot, save, save_folder, disk=_save_header(save_folder / save))
    return solo_used


def _savepoint(pilot, name=None):
    """No savepoint step: Madden writes <save>-AUTOSAVE after every advance, and Tab opens the
    Save-As dialog (which can overwrite the wrong file) — JR, 2026-11-10: never press Tab."""
    return "autosave"


def _mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _save_stamp(path):
    """A comparable fingerprint of a save file: `(mtime_ns, size)`, or None when it cannot be read.

    The second guard on the advance retry (M-3137 N1, audit-cp M-3150): a late sim whose hub header
    has not refreshed reads the same week, while the autosave's own file has already moved."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _save_sha(path):
    """The file's sha256 hex digest, or None when it cannot be read (T-22 F3/F4)."""
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def _save_bytes_id(path):
    """A comparable identity for a save file: `(stamp, sha256)`, or `(None, None)` if absent."""
    stamp = _save_stamp(path)
    if stamp is None:
        return (None, None)
    return (stamp, _save_sha(path))


def _offseason_start_refusal(disk):
    """Why a `sim-season` run may not start from this save, or None (JR's ruling, audit-c1 M-4403 F4).

    The pilot never sims through the offseason (`docs/reference/TUNING_LEAGUE.md` §6, JR
    2026-11-09): every offseason stage is driven one at a time through the save writer, because
    `sim_season` has no draft step — only `advance` runs `_simulate_draft`. Before the fix a run
    from an OFFSEASON save pressed the weekly advance through all 24 stages (and, once the proof
    counted them, reported a false season); it now hands back before anything is loaded or pressed.
    A PRESEASON start stays: the save's own header decides where the run starts (M-4391 F1).
    """
    if isinstance(disk, dict) and disk.get("phase") == "OFFSEASON":
        return ("sim-season does not start from an offseason save: the pilot never sims through the "
                "offseason (TUNING_LEAGUE.md §6) — drive each stage with `advance`, then sim from the "
                "preseason or regular season")
    return None


def _moved_since(before, path, save_path, auto_path):
    """True when `path` has been written since the run started (`before` holds the start mtimes).

    The preseason switch may take a WEEK read only from a save file this run's own advance wrote
    (audit-c1 M-4413 F2). An earlier stopped run's `-AUTOSAVE` can be the newest file in the
    folder and still sit at WEEK 2 from a previous season's advance; its mtime never moves during
    this run, so it is never the switch's answer. `before` None keeps the caller's old behaviour
    (nothing to compare against)."""
    if not isinstance(before, dict):
        return True
    key = "autosave" if Path(path) == Path(auto_path) else "save"
    start = before.get(key)
    if start is None:
        return True                  # the file was not there at the start: nothing to compare
    now = _mtime(path)
    return now is not None and now > start


def _settled_save_header(pilot, first, save_path, auto_path, before=None):
    """The newest save file's own header, taken only when two reads agree (the preseason switch).

    `advance` re-reads a stop over `SAVE_SETTLE_LOOKS` because Madden writes the autosave a beat
    after the sim overlay clears; the preseason→regular switch needs the same bound (audit-c1
    M-4403 F3). A single read there can name a run-ahead `-AUTOSAVE` an earlier stopped run left at
    WEEK 1 while the real advance is still a preseason stage, and the hub draws that stage exactly
    like a regular-season week. `first` is the read the caller already made; the polls go through
    `pilot.sleep` (never `time.sleep`), and a header that stops changing is the file's own answer.

    **Only a file written since this run started may answer** (audit-c1 M-4413 F2): a stale
    `-AUTOSAVE` at WEEK 2 with a lagging write still matched the hub's drawn stage `WEEK 3` before
    this rule, because the settle kept returning the stale file. `before` is the run's start
    mtimes; when the newest file has not moved, the poll waits. A settle that never sees a moved
    file returns None, so the caller stops with both reads rather than simming from a guess."""
    head = first
    moved = False
    for _ in range(SAVE_SETTLE_LOOKS):
        if not isinstance(head, dict):
            return head
        pilot.sleep(SAVE_SETTLE_POLL)
        path = _latest_save(save_path, auto_path)
        if not _moved_since(before, path, save_path, auto_path):
            continue
        moved = True
        again = _save_header(path)
        if _stop_key(again) == _stop_key(head):
            return again
        head = again
    if before is not None and not moved:
        return None
    return head


@job("sim-season")
def sim_season(pilot, save=None, to="regular-season-end", watcher=None, folder=None, quit=True, progress=None,
               franchise=None, managed=False, preflight=True, preflight_state=None,
               allow_changed_save=False, save_shas=None):
    """Load CAREER-TUNE-<name> from the franchise list, sim with NEXT WEEK until `to`, create a
    savepoint, and quit back to the franchise list. Refuses other saves and a running watcher
    before touching the PC. `franchise` (a TUNE-* tile name) says that franchise is already
    loaded: sim it in place instead of quitting to the list and loading it again.

    `managed=True` (`--managed`) is the managed-save allowance (P7-00e): it also accepts a
    CAREER-MU* save, the canonical franchise, and allows that save's own tile on CURRENT
    FRANCHISES for the run. CAREER-MUBASE stays refused (P7-00a). The watcher rule is unchanged:
    a managed run still needs `pipeline.watch_save` stopped and ingests its weeks afterwards.
    `franchise` must be the save's own tile on a managed run (P7-00e F1), and the quit guard is
    lifted only when the loaded franchise is that tile.

    **The preflight** (M-1843, `--no-preflight` to skip) runs before anything is loaded or pressed:
    this job drives the game already on screen, so its machine checks are `Madden27.exe` running,
    the saves folder holding `--save`, and the loaded-franchise record not naming another franchise
    the running game has open. Its answers ride on `result.json` as well as on a refusal.

    A `CAREER-TUNE-*` clone whose sha256 changed since its last recorded run is refused with both
    hashes named before anything is launched or pressed (`--allow-changed-save` overrides, and
    the receipt says so; MADDEN_PILOT.md §5.9).

    **A PRESEASON save decides the start, not the hub** (audit-c1 M-4391 F1): Madden draws the
    preseason hub exactly like a regular-season week (`2028: WEEK 3`), so the save's own header is
    the start and the stop after every advance until the save reaches the regular season. Before
    this rule a run from a `PRESEASON_3` save reported `ok` with `weeks_simmed: 0`. **An OFFSEASON
    save is refused before anything is loaded or pressed** (JR's ruling, 2026-12-10, audit-c1 M-4403
    F4): the pilot never sims through the offseason (TUNING_LEAGUE.md §6) — `advance` presses one
    stage at a time, and this job sims weeks.
    """
    why = save_name_refusal(save, managed=managed, verb="simmed")
    if why:
        return _refuse(why, save=save)
    if franchise:
        # P7-00e F1 / T-22: only the save's own tile, of its own class, may be simmed in place
        # (shared rule with advance/watch_game/boot_game/the stepped engine; M-5898 MED-1).
        why = franchise_refusal(save, franchise, verb="simmed")
        if why:
            return _refuse(why, save=save)
    try:
        kind, n = parse_target(to)
    except ValueError as e:
        return _refuse(str(e), save=save)
    if (watcher or watcher_running)():
        return _refuse("pipeline.watch_save is running: stop it first (a clone keeps the real "
                       "franchise's LeagueID, so the watcher would ingest it)", save=save)
    folder = Path(folder) if folder else saves_dir()
    recovered, park_why = recover_park(folder, watch=watcher, dry_run=getattr(pilot, "dry_run", False))
    if park_why:
        return _refuse(park_why, save=save)
    save_path, auto_path = folder / save, folder / f"{save}-AUTOSAVE"
    if folder.is_dir() and not save_path.is_file() and not getattr(pilot, "dry_run", False):
        return _refuse(f"no save {save} in {folder} (clone-save first)", save=save)
    # The clone's sha guard (JR 2026-11-19, M-2113 decision 7): a clone that no longer hashes to
    # what the last run left was written by something else, so the run is refused before the
    # preflight, the load or any key.
    sha_why = _guard_clone_sha(pilot, save, save_path, save_shas=save_shas,
                               allow_changed_save=allow_changed_save)
    if sha_why:
        return sha_why
    # The preflight (M-1843): this job drives the game already on screen, so its machine checks are
    # "Madden is running", the saves folder and the loaded-franchise record.
    checked = machine_preflight(pilot, save=save, folder=folder, launching=False, enabled=preflight,
                                **(preflight_state or {}))
    progress.update(preflight=checked)
    if not checked.get("ok"):
        return _preflight_refusal(checked, save=save)
    before = {"save": _mtime(save_path), "autosave": _mtime(auto_path)}
    tile = tile_name(save)
    if managed and str(save).upper().startswith(MANAGED_SAVE_PREFIX):
        # CURRENT FRANCHISES lets only TUNE-* tiles be confirmed; a managed save's own tile is
        # allowed for this run and nothing else (the catch-up does the same for the real save).
        _allow_tile(pilot, tile)
    progress.update(save=save, to=to, weeks_simmed=0, managed=bool(managed))

    disk = _UNREAD
    if franchise:
        # The operator says this franchise is already loaded: go straight to its hub. Checking
        # the screen here is wrong — the Advance menu is inside a franchise but is not a hub. What
        # the pilot itself loaded before this flag overwrote it is kept for the check below.
        asserted = norm(pilot.loaded_franchise or "")
        pilot.loaded_franchise = norm(tile_name(franchise))
    else:
        asserted = _UNREAD
        # The named save's own header, read before the load: a run that starts in the offseason is
        # refused with no franchise opened and no key pressed (JR's ruling, 2026-12-10, audit-c1
        # M-4403 F4 — the pilot never sims through the offseason, TUNING_LEAGUE.md §6).
        disk = _save_header(save_path)
        why = _offseason_start_refusal(disk)
        if why:
            return _refuse(why, save=save)
        _load_franchise(pilot, tile, save=save, folder=folder)
    head = _week_now(pilot, allow_unreadable=True)
    verified, missing = None, []
    if franchise:
        # P8-12 F3 (JR's ruling, M-1364 §4): an in-place run drives a franchise the operator says
        # is open. Read the truth off the hub the run just read and the save's own header — a
        # wrong load here sims and writes someone else's season (the M-0814/M-1349 defect class).
        # The save read is the fallback below's anyway, so it is made once and shared.
        disk = _save_header(_latest_save(save_path, auto_path))
        why = _offseason_start_refusal(disk)
        if why:
            return _refuse(why, save=save)
        _verify_named_franchise(pilot, save, franchise, head=head, disk=disk, folder=folder,
                                loaded=asserted, doing="sim")
        verified, missing = _franchise_verification(asserted, head, disk)
    if disk is _UNREAD:
        # On the load path the tile loads the named save, not a run-ahead autosave (`advance` uses
        # the same rule; M-3316 LOW-10). Keep `_latest_save` for the in-place path above.
        disk = _save_header(save_path)
    if head is None:
        head = disk
    if isinstance(disk, dict) and disk.get("phase") in ("PRESEASON", "OFFSEASON"):
        # A preseason or offseason save's own header is the stop, never the hub's (audit-c1 M-4391
        # F1): Madden draws the preseason hub exactly like a regular-season one (`2027: WEEK 3`),
        # and the colon band-read now gives that line an int week, so taking the hub made a run
        # started from a PRESEASON_3 save "arrive" at once (`status: ok`, `weeks_simmed: 0`). The
        # save decides the phase here exactly as `_advance_after_preflight` does for its own stop.
        head = disk
    if _week_header_unread(head) and isinstance(disk, dict) and isinstance(disk.get("week"), int):
        # A WEEK header with no digit proves nothing on its own; the save's own header does
        # (audit-c1 M-4342 N1). The hub's year is kept for the read, the save supplies the week.
        head = disk
    if head is None:
        week = _save_week(_latest_save(save_path, auto_path) if franchise else save_path)
        if week is None:
            pilot.stop("can't read the week from the hub or the save", Stuck)
        head = {"year": None, "phase": "WEEK", "week": week}
    if _week_header_unread(head):
        # Both the hub and the save header failed to name a week, and the hub still says WEEK:
        # an unknown week is never simmed (M-4342 N1). A PRESEASON or OFFSEASON save is the
        # exception the hub cannot show: its own header names the phase and its stage is the
        # stop, so a run started from it uses the disk header instead of stopping with no week
        # (audit-c1 M-4342 L1).
        if isinstance(disk, dict) and disk.get("phase") in ("PRESEASON", "OFFSEASON"):
            head = disk
        else:
            week = _save_week(_latest_save(save_path, auto_path) if franchise else save_path)
            if week is None:
                pilot.stop(f"the hub reads {head.get('year')} WEEK with no readable digit and the save "
                           f"has no week either: refusing to sim an unknown week", Stuck)
            head = {"year": head.get("year"), "phase": "WEEK", "week": int(week)}
    # The start week the end-of-season proof counts from is the SAVE's own header when it reads, and
    # the hub only as the fallback (M-3228 F2, audit-c1 M-3298 §4). The hub OCR slips on the
    # year-carrying header — `p5loopd/week_05/0021` and `week_01-6/0022` read `WEEK 1` where the save
    # held 7, `p5loop3/week_07-3/0030` `2021 WEEK 1` where it held 2027/17 — and every measured slip
    # reads the week LOWER. `proved_advances` is `start_week + regular_weeks >= 19`, so a low start
    # week makes the proof stricter and hands a complete season back at its end (the direction
    # M-3298 records; M-3293 had it backwards).
    save_week = disk.get("week") if isinstance(disk, dict) and isinstance(disk.get("week"), int) else None
    hub_week = head.get("week") if isinstance(head.get("week"), int) else None
    start_week = save_week if save_week is not None else hub_week
    preseason_start = isinstance(disk, dict) and disk.get("phase") in ("PRESEASON", "OFFSEASON")
    if preseason_start:
        # A run started in a preseason stage reaches the regular season at week 1, so
        # the end-of-season proof counts from week 1 (audit-c1 M-4391 F1): the save's own stage
        # index is not a regular-season week, and `save_week`/`hub_week` are both None here. (An
        # offseason start never gets this far: `_offseason_start_refusal` hands it back.)
        start_week = 1
    progress.update(start_week=start_week, start_phase=head["phase"], end_week=head.get("week"))
    start_phase = head["phase"]
    last_week_read = head.get("week") if head.get("phase") == "WEEK" and \
        isinstance(head.get("week"), int) else None
    weeks = 0
    regular_weeks = 0
    while not _done(kind, n, head):
        if weeks >= MAX_SIM_WEEKS:
            pilot.stop(f"simmed {weeks} weeks without reaching {to}", Stuck)
        pre = _mtime(_latest_save(save_path, auto_path))
        if not preseason_start:
            # The end-of-season proof counts regular-season advances only (audit-c1 M-4403 F2): a
            # preseason stage is not a week, so an advance taken before the regular season must
            # not loosen `start_week + regular_weeks >= 19`.
            regular_weeks += 1
        _sim_one_week(pilot, fingerprint=lambda: _save_stamp(_latest_save(save_path, auto_path)))
        weeks += 1
        new = _week_now(pilot, allow_unreadable=True)
        if preseason_start:
            # The hub draws a preseason stage exactly like a regular-season week (`2028: WEEK 3`),
            # so its int week is a stage, never the week to compare (audit-c1 M-4391 F1). Until the
            # save itself reaches the regular season the save's own header is the stop, as
            # `_advance_after_preflight` reads it after every advance; then the hub is read again.
            save_head = _save_header(_latest_save(save_path, auto_path))
            if not isinstance(save_head, dict):
                # The hub's int week is a stage here, so an unreadable save leaves the run with no
                # proof of where it is: hand back rather than count a preseason stage as a week.
                pilot.stop("the save's own header can't be read while the run is in the preseason: "
                           "the hub's week is a preseason stage, so the season can't be proved", Stuck)
            if save_head.get("phase") == "WEEK":
                # The switch from the preseason to the regular season is the one read taken with a
                # settle (audit-c1 M-4403 F3): a run-ahead `-AUTOSAVE` an earlier stopped run left
                # at WEEK 1, plus a lagging write, makes a single read name the wrong stop while
                # the hub draws the preseason stage as `WEEK 4`. Re-read over the bound `advance`
                # uses, and take only a save file this run's own advance wrote (audit-c1 M-4413
                # F2); if the save still says WEEK, the hub must read a week and agree on it, or
                # the run hands back instead of simming from a guess.
                save_head = _settled_save_header(pilot, save_head, save_path, auto_path, before=before)
                if not isinstance(save_head, dict):
                    pilot.stop("the save's own header can't be read at the preseason switch: the "
                               "hub's week is a preseason stage, so the season can't be proved", Stuck)
            if save_head.get("phase") in ("PRESEASON", "OFFSEASON"):
                new = save_head
            elif save_head.get("phase") == "WEEK":
                hub = _proven_head(new)
                if not (isinstance(hub, dict) and hub.get("phase") == "WEEK"
                        and isinstance(hub.get("week"), int)):
                    # A weekless hub proves no week, and the save's WEEK read is the one that may
                    # have come from a run-ahead autosave: without the hub's own week neither
                    # proves the stop (audit-c1 M-4413 F2).
                    pilot.stop(f"the preseason to regular-season switch reads {save_head.get('year')} "
                               f"WEEK {save_head.get('week')} from the save, but the hub has no "
                               f"readable week: neither proves the stop, so the run hands back "
                               f"instead of simming from a guess", Stuck)
                if isinstance(save_head.get("week"), int) \
                        and hub["week"] != save_head["week"]:
                    pilot.stop(f"the preseason to regular-season switch reads {save_head.get('year')} "
                               f"WEEK {save_head['week']} from the save and {hub.get('year')} WEEK "
                               f"{hub['week']} from the hub: neither proves the stop, so the run "
                               f"hands back instead of simming from a guess", Stuck)
                preseason_start = False
                new = hub or save_head
        if new is not None and new.get("phase") == "WEEK" and isinstance(new.get("week"), int):
            last_week_read = new["week"]
        if (new is None or _week_header_unread(new)) and isinstance(head.get("week"), int) \
                and head.get("phase") == "WEEK":
            # A bye week's hub shows nothing but "BYE WEEK", so the week can't be read from it.
            # A WEEK hub whose digit dropped proves nothing either (M-4342 N1): the advance
            # still moved exactly one week, and Madden wrote the autosave: the file's mtime
            # answers "did it move?" for free, where a reader snapshot costs a minute
            # (2026-11-10, ~1.2 min/week on a bye week vs ~25 s otherwise).
            post = _mtime(_latest_save(save_path, auto_path))
            if post is not None and pre is not None and post > pre:
                new = {"year": head.get("year"), "phase": "WEEK", "week": head["week"] + 1}
        if new is None or _week_header_unread(new):
            new = _save_header(_latest_save(save_path, auto_path))
        if new is None or _week_header_unread(new):
            # A bye week's hub shows only BYE WEEK: the advance moved exactly one week.
            if not isinstance(head.get("week"), int):
                pilot.stop("the hub has no week header and the week is unknown", Stuck)
            new = {"year": head.get("year"), "phase": "WEEK", "week": head["week"] + 1}
        if new["phase"] == "WEEK" and new.get("week") and new["week"] > 18:
            new = {"year": new.get("year"), "phase": "POSTSEASON", "week": None}
        if new == head:
            pilot.stop(f"the header didn't move the week off {head}", Stuck)
        head = new
        progress.update(weeks_simmed=weeks, end_week=head.get("week"), end_phase=head["phase"])
    if kind == "regular-season-end" and head.get("phase") != "WEEK" \
            and start_phase in ("WEEK", "PRESEASON", "OFFSEASON"):
        # `regular-season-end` is proved, not assumed (audit-cp M-3147 LOW-1): a hub card read as a
        # postseason phase ended a v1 baseline at week 16 (its save held 240 of 272 games played,
        # though only 13 weeks had been simmed) while the run still reported `ok`. Two proofs hold
        # it, and both must pass:
        #
        # * the last regular-season header the run itself read is week 18, and
        # * the run simmed enough weeks to get there (audit-cp M-3177 R1): one advance is one week,
        #   so a season that began at week S cannot be over before S + weeks simmed has passed week
        #   18 — that is 19, the postseason. `d48-rb-route-probe/iter_0000/pilot_1` read WEEK 13 as
        #   "WEEK 18" one advance after WEEK 12, so the week proof alone accepted a jump of six
        #   weeks and the mtime fallback then walked the header into POSTSEASON. Every complete run
        #   on disk satisfies S + weeks >= 19 (the 2026-11-30 replay's pairs are 1+18, 2+17, 3+16,
        #   4+15, 6+13, 12+7 and 14+5), and the known partials fail it (4+10, and 4+13 for each v1
        #   baseline). A run started in a preseason stage counts from week 1, the first
        #   regular-season week it can reach (audit-c1 M-4391 F1), and only its **regular-season**
        #   advances count (audit-c1 M-4403 F2): the stages before week 1 are not weeks, so they
        #   must not loosen the proof — D1 (a PRESEASON_1 start) and D4 (an OFFSEASON_0 start) were
        #   `ok` with the save at W16 and W10 because each pre-week-1 advance was counted as one.
        #
        # A phase word that arrives before either proof hands back naming all of it, instead of
        # reporting a season that was never simmed.
        proved_week = isinstance(last_week_read, int) and last_week_read >= 18
        proved_advances = isinstance(start_week, int) and start_week + regular_weeks >= 19
        if not (proved_week and proved_advances):
            counted = f"{weeks} advance(s) from week {start_week}"
            if regular_weeks != weeks:
                counted += f" (only {regular_weeks} of them a regular-season week)"
            pilot.stop(f"sim-season stopped at {head} after {weeks} week(s) from week {start_week}, but the "
                       f"last regular-season header it read was week {last_week_read} and {counted} "
                       f"cannot pass week 18: the regular season is not complete, so "
                       f"the run is handed back rather than reported ok", Stuck)
    saved = _savepoint(pilot, tile_name(save).removesuffix("-AUTOSAVE"))
    if not save.upper().endswith("-AUTOSAVE") and auto_path.is_file() and \
            (_mtime(auto_path) or 0) > (_mtime(save_path) or 0):
        # JR: to make a real save, copy the autosave over the named save (no Tab). Atomic, so a
        # Ctrl-C leaves the old save rather than half a clone (audit-10 M-2214 N2).
        replace_with_copy(auto_path, save_path)
        saved = "autosave (copied to the named save)"
    progress.update(saved=saved)
    if quit:
        # A managed save is the real franchise, and quitting writes its autosave — which is exactly
        # how this job makes the named save and closes the franchise for the league office. `--managed`
        # is the operator's explicit permission, so it lifts the TUNE-only quit guard (catalog
        # `quit_guard`) for this route only, through the same switch the `quit` job calls allow_quit.
        # P7-00e F1 (audit M-0814): the lift belongs to the save's own tile, not to the flag alone.
        # If the hub turns out to be another franchise, quitting it would write that franchise's
        # autosave, so the guard stays up and the run stops Forbidden instead.
        lifted = bool(managed) and norm(pilot.loaded_franchise or "") == norm(tile_name(save))
        pilot.goto("FRANCHISE_LIST", allow_quit=lifted)
    after = {"save": _mtime(save_path), "autosave": _mtime(auto_path)}
    result = {"status": "ok", "save": save, "to": to, "save_path": str(save_path), "autosave_path": str(auto_path),
              "start_week": progress.get("start_week"), "end_week": head.get("week"), "end_phase": head["phase"],
              "weeks_simmed": weeks, "saved": saved, "quit": quit, "managed": bool(managed),
              "written": {k: (after[k] is not None and after[k] != before[k]) for k in after},
              "park_recovery": recovered, "preflight": checked}
    if franchise:
        result["franchise_verified"] = verified
        if missing:
            result["franchise_missing"] = missing
    return result


# ------------------------------------------------------------------------------- advance
# The bounded settle before an advance is called a stop (M-3276 HIGH-2, M-3282 HIGH-2): Madden
# writes the autosave a beat after the sim overlay clears, so the stop is re-read over this many
# `SAVE_SETTLE_POLL` polls (through `pilot.sleep`, never `time.sleep` — LOW-4) and the copy is made
# only after the last read.
SAVE_SETTLE_LOOKS = 3
SAVE_SETTLE_POLL = 2.5


@job("advance")
def advance(pilot, save=None, franchise=None, quit=True, watcher=None, folder=None, progress=None,
            preflight=True, preflight_state=None, allow_changed_save=False, save_shas=None,
            park=False, year=None):
    """Advance a CAREER-TUNE-* franchise exactly ONE stop: a regular-season week, a playoff round or
    one offseason stage (P2-03). It reads the stop before and after, copies Madden's autosave over
    the named save, and quits to the franchise list so the league office can write the file.

    One advance is one press of the advance action: the stage loop never sims through the
    offseason (TUNING_LEAGUE.md §6). `franchise` says the TUNE-* franchise is already loaded.

    **`year` is the season the caller means to walk** (audit-c1's M-4446 MED, 2026-12-11): a save
    whose own header names another year is refused before anything is loaded or pressed, so a
    season driver can never walk a 2028 save labelled "2027" (the M-4438 resume episode). None
    means the caller makes no claim and the guard is not applied.

    **The preflight** (M-1843, `--no-preflight` to skip) runs before the first press: a running
    `Madden27.exe`, the saves folder holding `--save`, and the loaded-franchise record, with its
    answers on `result.json` as well as on a refusal.

    A `CAREER-TUNE-*` clone whose sha256 changed since its last recorded run is refused with both
    hashes named before anything is launched or pressed (`--allow-changed-save` overrides, and
    the receipt says so; MADDEN_PILOT.md §5.9).
    """
    if not save or not str(save).upper().startswith(TUNE_SAVE_PREFIX) or not _valid_save_name(save):
        return _refuse(f"only {TUNE_SAVE_PREFIX}* saves are advanced, not {save!r}", save=save)
    if franchise:
        # T-22 M-5756 / M-5898 MED-1: the named save and the confirmed --franchise tile must be
        # the same league before any key, sim or copy, independently of the machine preflight.
        why = franchise_refusal(save, franchise, verb="advanced")
        if why:
            return _refuse(why, save=save)
    if (watcher or watcher_running)():
        return _refuse("pipeline.watch_save is running: stop it first (a clone keeps the real "
                       "franchise's LeagueID, so the watcher would ingest it)", save=save)
    folder = Path(folder) if folder else saves_dir()
    recovered, park_why = recover_park(folder, watch=watcher, dry_run=getattr(pilot, "dry_run", False))
    if park_why:
        return _refuse(park_why, save=save)
    save_path, auto_path = folder / save, folder / f"{save}-AUTOSAVE"
    if folder.is_dir() and not save_path.is_file() and not getattr(pilot, "dry_run", False):
        return _refuse(f"no save {save} in {folder} (clone-save first)", save=save)
    if year is not None and not getattr(pilot, "dry_run", False):
        # The year guard is a read of the named save's own header, before the sha guard, the
        # preflight or any key (M-4446 run-driver MED).
        try:
            mismatch = season_year_mismatch(_save_header(save_path), year)
        except Exception:                       # noqa: BLE001 - an unreadable save is caught below
            mismatch = None
        if mismatch is not None:
            return _refuse(f"{save} reads {mismatch[0]}, not the {year} this advance was told to "
                           f"walk: refusing before loading or pressing anything", save=save)
    # The clone's sha guard (JR 2026-11-19, M-2113 decision 7): this job writes the named save
    # (the autosave copy), so a clone another writer changed is refused before the preflight or
    # any key.
    sha_why = _guard_clone_sha(pilot, save, save_path, save_shas=save_shas,
                               allow_changed_save=allow_changed_save)
    if sha_why:
        return sha_why
    # The preflight (M-1843): `advance` drives the game already on screen, exactly as `sim-season`
    # does, so the same machine checks apply before it presses anything.
    checked = machine_preflight(pilot, save=save, folder=folder, launching=False, enabled=preflight,
                                **(preflight_state or {}))
    progress.update(preflight=checked)
    if not checked.get("ok"):
        return _preflight_refusal(checked, save=save)
    active_park = os.environ.get("MU_PILOT_ACTIVE_PARK")
    solo_requested = bool(active_park)
    park_info = None
    if park and not franchise:
        if active_park and unrestored_park(folder) is not None:
            solo_requested = True
        else:
            park_info = park_saves(save, managed=False, folder=folder, watch=watcher,
                                   dry_run=getattr(pilot, "dry_run", False))
            if not park_info.get("ok"):
                return _refuse(park_info["why"], save=save, park=park_info, preflight=checked)
            solo_requested = bool(park_info and park_info.get("ok"))
    try:
        return _advance_after_preflight(
            pilot, save=save, franchise=franchise, quit=quit, folder=folder, progress=progress,
            save_path=save_path, auto_path=auto_path, recovered=recovered, checked=checked,
            solo_requested=solo_requested, park_info=park_info,
        )
    finally:
        if park_info:
            _finish_park(pilot, park_info, folder=folder, watch=watcher)


def _advance_after_preflight(pilot, *, save, franchise, quit, folder, progress, save_path,
                             auto_path, recovered, checked, solo_requested, park_info):
    if franchise:
        # P8-12 F3: the flag says the TUNE-* franchise is open; what the pilot loaded itself says
        # whether it is. Keep that actual record as the only identity evidence (audit-codex-5
        # M-5640 F1): never write the requested tile into `pilot.loaded_franchise`, or a refusal
        # would leave the flag as "proof" for a retry on the same Pilot.
        asserted = norm(pilot.loaded_franchise or "")
    else:
        asserted = _UNREAD
        _load_franchise(pilot, tile_name(save), save=save, folder=folder, solo=solo_requested,
                        save_first=True)
    frame, screen0 = pilot.look()
    dry_run = bool(getattr(pilot, "dry_run", False))
    # Tile identity is proved before any key (the draft tab walk below included): a mismatched or
    # missing in-place record stops with zero keys, sims or copies (audit-c5 M-5640 F1).
    if franchise:
        _verify_loaded_tile(pilot, franchise, loaded=asserted, doing="advance")
    if screen0 not in HUBS:
        pilot.stop(f"advance: {screen0} is not a hub; no advance route is catalogued for it", Unknown)
    if franchise and not asserted and not dry_run:
        # F1 (audit-c5, M-5468): without a confirmed tile record there is no proof the open
        # league is this save's, so refuse before pressing a week on a different league.
        pilot.stop(f"no confirmed tile for {tile_name(franchise)}; load it with "
                   f"`advance --save` (no `--franchise`) or `boot-game`",
                   Stuck, safety=True)
    # Save-first (T-22, M-5328): the before-state is the named save's own header — the file the
    # game itself will load — never an autosave ahead of it (M-3276 MED-3) and never the hub's
    # OCR week. `_latest_save` prefers an autosave that runs ahead; that is not the from-stop.
    # Read it before any key, including the draft tab walk (audit-c5 M-5640): a live unreadable
    # named save has no proof and must stop without pressing anything.
    before_save = _save_header(save_path)
    # Save-first is authoritative on every live run (T-22 F2, audit-c5 M-5468): the hub-OCR
    # fallback belongs to a dry-run fake with no save header only. On a live run an unreadable
    # named save stops before any press.
    save_first = (not dry_run) or isinstance(before_save, dict)
    if save_first and before_save is None:
        pilot.stop(f"advance: {_save_first_verdict(None, None)['why']}", Stuck, safety=True)
    if screen0 not in DRAFT_SCREENS and pilot.frame.has("DRAFT") and not pilot.frame.has("GAMEDAY"):
        # Draft week replaces the GAMEDAY tab with a DRAFT tab, and the hub loads on whichever
        # tab was last open: walk back to it, because simming the draft is this stop's advance
        # (2026-11-10, p2g: the hub loaded on MANAGE ROSTER and the advance had no route). Only
        # after the tile identity and live named header above are proved (audit-c5 M-5640).
        for _ in range(3):
            pilot.press("z")
            frame, screen0 = pilot.look()
            if screen0 in DRAFT_SCREENS:
                break
    _settle_hub_look(pilot)
    frame = getattr(pilot, "frame", frame)
    settled_screen = getattr(pilot, "screen", None)
    if settled_screen:
        screen0 = settled_screen
    hub_head = read_header(frame)
    before = before_save if save_first else _proven_head(hub_head)
    verified, missing = None, []
    if franchise:
        # P8-12 F3 (JR's ruling, M-1364 §4): this job presses the advance and then copies the
        # autosave over the named save, so an in-place run on the wrong franchise writes the wrong
        # save. The tile identity is still checked; the hub header is evidence only (save-first).
        verified, missing = _franchise_verification(asserted, hub_head, before_save)
    if screen0 not in HUBS:
        pilot.stop(f"advance: {screen0} is not a hub; no advance route is catalogued for it", Unknown)
    if before is None:
        pilot.stop(f"advance: cannot read a stop before pressing — {save}'s own header did not "
                   f"read and the hub header carries no year/week either; refusing to press blind",
                   Stuck)
    progress.update(save=save, from_screen=screen0, from_stop=before)
    named_id_before = _save_bytes_id(save_path) if save_first else None
    auto_id_before = _save_bytes_id(auto_path) if save_first else None
    if screen0 in DRAFT_SCREENS:
        _simulate_draft(pilot)
    else:
        # a new offseason screen is the point of P2-02, so stop after a minute rather than four
        _sim_one_week(pilot, timeout=ADVANCE_STOP_TIMEOUT,
                      fingerprint=lambda: _save_stamp(_latest_save(save_path, auto_path)))
    # The sim lands on the coach-progress tabs first, then on the hub behind them. Its header is
    # recorded once as `hub_read` evidence only — the save-first decision never reads it. A run
    # with no save header to read (a dry-run fake) falls back to the hub header the way the job
    # always did.
    landing = pilot.screen
    if save_first:
        hub_read = _passive_hub_header(pilot)
    else:
        hub_read = _proven_head(_week_now(pilot, allow_unreadable=True))
    # Quit BEFORE reading and deciding: Madden writes `<save>-AUTOSAVE` on the advance and flushes
    # it on the quit, so the autosave's own header is the authoritative after-stop and the copy
    # is made only after that decision (T-22, M-5328).
    if quit:
        pilot.goto("FRANCHISE_LIST")

    def _read_auto():
        head = _save_header(auto_path)
        if isinstance(head, dict):
            return head
        if save_first:
            # a missing autosave is the stop staying put; an unreadable existing file is a stop
            return before if not auto_path.is_file() else None
        return hub_read

    after = _read_auto()
    settle = 0
    if save_first:
        same = after is not None and _stop_key(after) == _stop_key(before)
        unreadable = after is None and auto_path.is_file()
        if same or unreadable:
            # M-3276 HIGH-2 / M-3282 HIGH-2: Madden writes the autosave a beat after the sim
            # overlay clears, so re-read over a bounded settle before deciding. F4b (audit-c5,
            # M-5468): a transiently unreadable file is settled too, never an instant hand-back.
            for settle in range(1, SAVE_SETTLE_LOOKS + 1):
                pilot.sleep(SAVE_SETTLE_POLL)       # the pilot's own clock, never `time.sleep`
                after = _read_auto()
                if after is not None and _stop_key(after) != _stop_key(before):
                    break
    named_unchanged = True
    autosave_written = True
    if save_first:
        # F3 (audit-c5, M-5468): sha256 catches a same-mtime same-size rewrite as well as a
        # changed stamp; the autosave must have been written by THIS advance (a leftover ahead
        # of the named save is unchanged and refused).
        named_unchanged = _save_bytes_id(save_path) == named_id_before
        autosave_written = not (auto_path.is_file()
                                and _save_bytes_id(auto_path) == auto_id_before)
    autosave_newer = True
    if save_first and auto_path.is_file() and save_path.is_file():
        auto_m, save_m = _mtime(auto_path), _mtime(save_path)
        autosave_newer = auto_m is not None and save_m is not None and auto_m > save_m
    judged_sha = None
    if save_first and isinstance(after, dict) and auto_path.is_file():
        # F4 (audit-c5, M-5468): the verdict is made on stable bytes — hash the file and re-read
        # its header; a change while it is being judged refuses before any copy.
        judged_sha = _save_sha(auto_path)
        again = _save_header(auto_path)
        if again is None or _stop_key(again) != _stop_key(after):
            pilot.stop(f"advance: the autosave changed while its header was being judged "
                       f"({_head_words(after)} -> {_head_words(again)}): refusing to copy it "
                       f"over {save}", Stuck)
    verdict = _save_first_verdict(before, after, hub_read=hub_read,
                                  named_unchanged=named_unchanged,
                                  autosave_newer=autosave_newer, one_stop=True,
                                  settle_looks=settle, autosave_written=autosave_written)
    if not verdict["ok"]:
        # Refused before any copy: the named save stays at the from-stop and the autosave stays
        # on disk for inspection.
        pilot.stop(verdict["why"], Stuck)
    written = {}
    if not save.upper().endswith("-AUTOSAVE") and auto_path.is_file() and \
            (_mtime(auto_path) or 0) > (_mtime(save_path) or 0):
        if save_first:
            if judged_sha is None:
                pilot.stop(f"advance: {auto_path.name} could not be hashed before the copy: "
                           f"refusing to copy bytes that were not judged", Stuck)
            try:
                replace_with_copy(auto_path, save_path, expected_sha=judged_sha)
            except SaveCopyChanged as exc:
                pilot.stop(f"advance: {exc}", Stuck)
            copied = _save_header(save_path)
            if _stop_key(copied) != _stop_key(after):
                pilot.stop(f"advance: the copied named save reads {_head_words(copied)}, not the "
                           f"judged {_head_words(after)}: the autosave changed between the "
                           f"decision and the copy", Stuck)
        else:
            replace_with_copy(auto_path, save_path)     # Madden's autosave is the save (never Tab)
        written = {"save": True}
    loaded = pilot.loaded_franchise
    result = {"status": "ok", "save": save, "franchise": loaded, "from": before,
              "to": after, "from_screen": screen0, "to_screen": landing, "quit": quit,
              "written": written, "saved": "autosave", "park_recovery": recovered,
              "preflight": checked, "stop_source": "save_first" if save_first else "hub_ocr_fallback",
              "hub_read": hub_read, "settle_looks": settle}
    if park_info is not None:
        result["park"] = park_info
    if franchise:
        result["franchise_verified"] = verified
        if missing:
            result["franchise_missing"] = missing
    return result


# ------------------------------------------------------------------------------- watch_game
SIM_SCREENS = ("SUPERSIM_MENU", "SUPERSIM_JUMP_FORWARD")


def _allow_play_season_game(pilot):
    """The guarded allowance both game-starting jobs share: HUB_GAMEDAY's `confirm_ok` keeps
    ADVANCE WEEK alone (the catalog is never widened); PLAY SEASON GAME is added to the pilot's
    own policy for this run, exactly as the spike's guard did (spike S-1)."""
    pilot.policy.setdefault("HUB_GAMEDAY", [])
    if "PLAY SEASON GAME" not in pilot.policy["HUB_GAMEDAY"]:
        pilot.policy["HUB_GAMEDAY"].append("PLAY SEASON GAME")


def _chain_budget(pilot, deadline, cap, what):
    """The seconds one wait may have: what is left of the chain's `deadline`, capped by `cap`.

    P8-12 F6: `--timeout` is documented as a cap on the whole game-start chain, but `_open_game`
    used to hand one number to each of its waits afresh, so three waits of up to 90 s plus the
    kickoff's 150 s could run about 360 s past a 180 s budget. Every wait in the chain now asks
    here instead, so their sum cannot pass the deadline; a spent budget stops *before* the wait
    that would overrun it, and boot-game turns that stop into its hand-back.

    `deadline is None` means the caller has no chain budget (watch-game), and the wait is just
    capped by `cap` as before. `pilot.clock()` is the pilot's own clock (the fake clock in tests).
    """
    if deadline is None:
        return cap
    left = float(deadline) - pilot.clock()
    if left <= 0:
        _budget_stop(pilot, what)
    return min(float(cap), left)


def _budget_stop(pilot, what):
    """The spent-budget stop, naming the screen the game is actually on (P8-12 F6-C).

    The last screen the pilot looked at is not necessarily the one on screen: a press made
    inside the budget can move the game on (R3 fired READY's Space at 120.2 s on a 120 s
    budget), and the hand-back is acted on by JR, so it must describe what is really there. One
    look costs nothing a key could change and cannot open anything; when it stops itself
    (Forbidden, or a long UNKNOWN run) that stop is the truthful one and stands.
    """
    pilot.look()
    pilot.stop(f"boot-game: the --timeout budget is spent, so the pilot stopped before {what} "
               f"rather than press on with no time left (the chain from GAMEDAY to the target "
               f"is capped by --timeout); nothing more was pressed", Stuck)


def _chain_spent(pilot, deadline, what):
    """Stop before a press group when the chain's budget is already spent (P8-12 F6-B).

    `_chain_budget` is asked before every wait, but a wait may return on its very last look at
    or past the deadline (`wait_known` looks before it checks the clock), and the press group
    between that wait and the next one used to run with no budget left: on 2026-11-13 the
    audit's R2 fired the pregame pivot's Space at 60.4 s on a 60 s budget and R3 fired READY's
    at 120.2 s on 120 s. **No confirm is pressed at or after the deadline.** A group is also
    checked a second time after its `highlight`, because moving the border is one press and wait
    per step: a cursor key that started inside the budget can land just past it, and `right` on
    the hub is harmless where the Space after it starts a game. Because `_budget_stop` looks
    first, the hand-back names the screen the game is really on (F6-C).

    `deadline is None` means there is no chain budget (watch-game), and this does nothing.
    """
    if deadline is None:
        return
    if float(deadline) - pilot.clock() > 0:
        return
    _budget_stop(pilot, what)


def _open_game(pilot, timeout=PREGAME_TIMEOUT, deadline=None):
    """HUB → GAMEDAY → PLAY SEASON GAME → the pregame pivot's unlabelled SELECT.

    Shared by watch-game (which then kicks off) and boot-game (which hands back before any
    football key). The pregame pivot's only control is a SELECT hint that does not OCR as a
    label, so its Space is pressed directly; READY, if it comes next, is left to the caller.
    Returns the screen the game opened on (normally GAME_PREGAME_READY).

    The card is two catalogued screens because Windows OCR reads its BACK footer only sometimes
    (M-1801, 2026-11-16): GAME_PREGAME_PIVOT when BACK is read, GAME_PREGAME_PRIMETIME when it is
    not. Both are the same presentation card with the same one unlabelled control, so both take
    the identical SELECT press here — before that, a frame without BACK read UNKNOWN and the run
    sat on the card until the chain budget ran out.

    `deadline` is the chain's one budget (P8-12 F6): each wait takes only what is left of it
    (`_chain_budget`), so `--timeout` caps the whole route instead of every wait separately.
    """
    _allow_play_season_game(pilot)
    start_screens = ["GAME_PREGAME_READY", "GAME_KICKOFF", "GAME_KICKOFF_RECEIVE", "GAME_PLAY_CALL"]
    _, screen = wait_known(pilot, HUBS, _chain_budget(pilot, deadline, timeout, "a franchise hub"),
                           poll=1.0, what="a franchise hub")
    if screen != "HUB_GAMEDAY":
        # the hop's own settle is bounded too, or one slow hop could sit 30 s past the deadline.
        # Its retry time is the caller's `timeout` (90 s in watch-game, which has no chain
        # deadline): a hop given only 30 s has no room for one swallowed Tab, which F6-A saw stop
        # watch-game on HUB_WEEKLY at 30.6 s where the parent retried and opened the game.
        hop = _chain_budget(pilot, deadline, timeout, "GAMEDAY")
        pilot.goto("HUB_GAMEDAY", timeout=hop, hop_timeout=min(30.0, hop))
    _chain_spent(pilot, deadline, "PLAY SEASON GAME")
    pilot.highlight("PLAY SEASON GAME")
    # `highlight` moves the cursor with one press and wait per step, so a group that starts just
    # inside the budget can be at the deadline when it confirms — and that Space starts a game.
    # The cursor keys are harmless; the confirming key is the one that must never cross (F6-B).
    _chain_spent(pilot, deadline, "PLAY SEASON GAME")
    pilot.confirm_on("HUB_GAMEDAY", "PLAY SEASON GAME", wait=2.5)
    _, screen = wait_known(pilot, ["GAME_PREGAME_PIVOT", "GAME_PREGAME_PRIMETIME",
                                   "GAME_PREGAME_READY"],
                           _chain_budget(pilot, deadline, timeout, "the pregame"), poll=1.0,
                           what="the pregame")
    if screen in PREGAME_SELECT_SCREENS:
        _chain_spent(pilot, deadline, "the pregame pivot's SELECT")
        pilot.press("select", _confirm=True, wait=2.5)
        _, screen = wait_known(pilot, start_screens,
                               _chain_budget(pilot, deadline, timeout, "the ready screen"),
                               poll=1.0, what="the ready screen")
    return screen


def _start_game(pilot):
    """GAMEDAY's PLAY SEASON GAME → pregame → READY → the intro → kickoff, and how it started.

    Only this job starts a game. HUB_GAMEDAY's `confirm_ok` stays `["ADVANCE WEEK"]`: PLAY
    SEASON GAME is added to the pilot's own policy for this run, exactly as the spike's guard
    did (spike S-1; the catalog is never widened). The pregame pivot's only control is a SELECT
    hint that does not OCR as a label, so its Space is pressed directly; READY is highlighted
    on arrival and confirmed through the catalog. The broadcast intro needs no press: measured at
    about 61 s from READY to the kickoff (2026-11-13, P8-12 F6).

    Returns ``(screen, how)``. ``how`` is ``"kicking"`` when this team kicks (the catalogued
    GAME_KICKOFF, Space held 1.5 s), ``"receiving"`` when the receiving view auto-advanced to
    the play call (F8: the CPU kicks, no agent key), or ``"in-play"`` when the kickoff frame was
    already gone by the first look (a late attach). The receiving view is never sent the
    kicker's Space hold: it carries no kick controls and its measured transition needs none.
    """
    screen = _open_game(pilot)
    if screen == "GAME_PREGAME_READY":
        pilot.highlight("READY")
        pilot.confirm_on("GAME_PREGAME_READY", "READY", wait=3.0)
        screen = None
    if screen is None:
        _, screen = wait_known(pilot, ["GAME_KICKOFF", "GAME_KICKOFF_RECEIVE", "GAME_PLAY_CALL"],
                               GAME_INTRO_TIMEOUT, poll=2.0, what="kickoff")
    if screen == "GAME_KICKOFF":
        pilot.press("select", hold=KICK_HOLD, _confirm=True, wait=2.0)   # a hold, not a tap (S-1)
        return screen, "kicking"
    if screen == "GAME_KICKOFF_RECEIVE":
        # Measured: the receiving view needs no key; the CPU kicks and Madden advances to the
        # offensive play call on its own (F8). Require the scorebug clock as context so a
        # KICKOFF ticker alone can never start this branch, then wait for the real transition.
        # Also accept GAME_KICKOFF if a pre-play-call kickoff scorebug banner appeared before
        # the kicking team's kickoff play-call panel and then transitioned into GAME_KICKOFF.
        if read_game_clock(pilot.frame) is None:
            pilot.stop("watch-game: the receiving kickoff frame has no readable scorebug clock; "
                       "not sending any key to a kick state nobody has measured", Stuck)
        _, screen = wait_known(pilot, ["GAME_PLAY_CALL", "GAME_KICKOFF"], GAME_INTRO_TIMEOUT, poll=2.0,
                               what="the automatic receiving kickoff transition to the play call")
        if screen == "GAME_KICKOFF":
            pilot.press("select", hold=KICK_HOLD, _confirm=True, wait=2.0)   # a hold, not a tap (S-1)
            return screen, "kicking"
        return screen, "receiving"
    return screen, "in-play"


def _write_ready(pilot, save, target, hold, clock, ready_token=None, started=None):
    """Write this invocation's ready-for-recording marker immediately before the hold.

    The mod-check driver accepts only a marker carrying the token it passed, from this process's
    pid, naming the cue's anchor; the remaining hold must still cover the recording. This is the
    job's own "I am holding now" signal (F1/F3), not a historical screen classification. A look
    is deliberately not taken: a look refocuses Madden while the caller is about to record.
    """
    now = time.time()
    stamp = datetime.datetime.now()
    payload = {
        "job": "watch-game", "save": save, "route": "supersim" if target == "halftime" else target,
        "anchor": WATCH_ANCHORS[target], "screen": pilot.screen,
        "clock": clock, "hold_seconds": int(hold),
        "ready_token": ready_token, "pid": os.getpid(), "started": started,
        "ready_at": stamp.isoformat(timespec="seconds"),
        "hold_until_epoch": now + float(hold),
        "hold_until": (stamp + datetime.timedelta(seconds=float(hold))).isoformat(timespec="seconds"),
    }
    if target == "halftime":
        # F1 stays open: nothing in this job has observed the show itself. The marker says so,
        # so a later reader cannot mistake "holding after the last-play route" for the show.
        payload["show_observed"] = False
        payload["show_note"] = ("the halftime show itself is unmeasured; this marker only says the "
                                "route reached its last-play hold")
    Path(pilot.run_dir).mkdir(parents=True, exist_ok=True)
    (Path(pilot.run_dir) / READY_FILE).write_text(json.dumps(payload, indent=1, default=str))


def _record_seconds_refusal(record_seconds):
    """None when `--record-seconds` is usable, else the message a refusal reports.

    Checked by `watch_game` before any PC action (M-1284 M3: -5 and 601 used to be refused only
    after the franchise load, the kickoff and the whole halftime recipe, which left the game
    running at halftime). `None` means "record nothing"; every number must be a whole 1..600, so
    0 is refused rather than silently recording nothing.
    """
    if record_seconds is None:
        return None
    if isinstance(record_seconds, bool):
        return f"--record-seconds must be a whole number of seconds, not {record_seconds!r}"
    try:
        seconds = int(record_seconds)
        whole = float(record_seconds) == seconds
    except (TypeError, ValueError):
        return f"--record-seconds must be a whole number of seconds, not {record_seconds!r}"
    if not whole:
        return f"--record-seconds must be whole seconds, not {record_seconds!r}"
    if not 1 <= seconds <= RECORD_MAX_S:
        return (f"--record-seconds {seconds} is outside 1-{RECORD_MAX_S}; omit it to record nothing")
    return None


def _record_during_hold(pilot, record_seconds, hold_seconds):
    """Start the chained capture and hand back its thread and stop event.

    The hold is the segment (it starts on the last play and runs through the show), so the capture
    is stopped when the hold ends; `--record-seconds` may be longer than the hold without keeping
    the game open. JR, 2026-11-13: without this a caller had to hand-roll a recorder and lost the
    end of a three-minute halftime show. M-1284 M3: the frame recorder is the pilot's own driver
    (a fake in tests, `win` live) rather than `capture`'s default `win.call`, and the caller
    starts this before the half's last snap, not after it.
    """
    if not record_seconds or getattr(pilot, "dry_run", False):
        return None                       # a dry run touches no PC, so it records nothing
    why = _record_seconds_refusal(record_seconds)
    if why:
        pilot.stop(f"watch-game: {why}", Forbidden)
    import threading

    from tools.madden_pilot import capture

    seconds = int(record_seconds)
    stop = threading.Event()
    box: dict = {}
    driver = getattr(pilot, "driver", None)
    call = getattr(driver, "call", None)

    def _run():
        try:
            box["result"] = capture.capture(Path(pilot.run_dir) / "clips", seconds=seconds,
                                            call=call if callable(call) else None,
                                            should_stop=lambda index: stop.is_set())
        except Exception as exc:                      # noqa: BLE001 - report it, never crash the job
            box["result"] = {"error": f"{type(exc).__name__}: {exc}", "frames": 0}

    thread = threading.Thread(target=_run, daemon=True, name="pilot-capture")
    thread.start()
    return {"thread": thread, "stop": stop, "box": box, "seconds": seconds}


def _hold(pilot, seconds):
    """Press nothing for `seconds` and report the screen it ended on: the job's whole point.

    The caller is recording while this runs, so no look is taken mid-hold either (a look
    refocuses Madden); the one look at the end is what the result reports.
    """
    pilot.sleep(seconds)
    return pilot.look()[1]


def _visible_options(pilot):
    """The menu rows actually on the frame, in screen order, under their catalog names.

    The catalog's option list is what the menu can contain, not what this game state shows
    (F7: the live pause menu has 9 rows, not the catalog's 11). A row is found by its own OCR
    text; ``SUPER`` and its ``SUPER SIM`` tooltip are the same row. A screen's ``aliases`` map
    covers a measured truncated reading of the same row (``JUMP TO NEXT`` for JUMP TO NEXT
    PLAY, F9) without matching a different action.
    """
    spec = pilot.spec()
    options = [str(option) for option in (spec.get("options") or [])]
    aliases = spec.get("aliases") or {}
    found = []
    for index, option in enumerate(options):
        box = pilot.frame.find(option) if pilot.frame else None
        if box is None:
            for reading in aliases.get(option) or []:
                box = pilot.frame.find(reading) if pilot.frame else None
                if box:
                    break
        if box is None and norm(option) == "SUPER":
            box = pilot.frame.find("SUPER SIM") if pilot.frame else None
        if box is None and norm(option) == "SUPER SIM":
            box = pilot.frame.find("SUPER") if pilot.frame else None
        if box:
            found.append((float(box[1]), float(box[0]), index, option))
    found.sort()
    return [option for *_, option in found]


def _pin_highlight(pilot, label):
    """Put the visible selection on `label`, verified from the frame at every step.

    The old pin pressed ``len(catalog options)`` Ups then a catalog-index number of Downs and
    trusted a shadow cursor (F7). That silently activated STATS or COACHING on the measured
    9-row pause menu. This pin uses the rows actually on screen, walks Up to the top only as
    navigation, then steps Down one row at a time and reads the selected row each time; it
    stops before Space when the target never becomes selected. A wrapped, clamped or
    disabled-skipping menu is covered because every visible row is visited at most once.
    """
    if pilot.screen is None:
        pilot.look()
    options = _visible_options(pilot)
    if not any(same_option(label, option) for option in options):
        pilot.stop(f"watch-game: {label!r} isn't visible on {pilot.screen} "
                   f"(visible rows: {options}); not pressing blind", Stuck)
    pilot.press("up", times=max(1, len(options)))     # bounded navigation to the top
    pilot.look()
    seen = []
    for _ in range(len(options) + 1):
        current = pilot.highlighted(labels=options)
        seen.append(current)
        if current is not None and same_option(current, label):
            return
        pilot.press("down", wait=0.6)
        pilot.look()
    pilot.stop(f"watch-game: could not establish {label!r} on {pilot.screen}; selection read "
               f"{seen}; not pressing Space", Stuck)


def _first_play_not_run(pilot):
    """True on the play call of the game's first play: Q1 at the kickoff clock, no snap run yet.

    M-1267 (2): SUPER SIM is absent from the pause menu until a play has been played, so a pause
    taken right after a kickoff is a menu with no row to reach. The clock is the evidence that
    needs no football key: the kickoff hands the ball over at the start of Q1, and every later Q1
    play call has less on it than `FIRST_PLAY_CLOCK_S`. JR's Q2 (take the first snap so the row
    appears, or stop) is open, so this only lets the job stop with the real cause instead of
    spending three resumes on a play call that never advances.
    """
    clock = read_game_clock(getattr(pilot, "frame", None))
    if not clock or _sim_quarter(clock) != 1:
        return False
    return int(clock.get("seconds") or 0) >= FIRST_PLAY_CLOCK_S


def _wait_dead_ball(pilot, timeout=DEAD_BALL_TIMEOUT, poll=1.0):
    """Resume play and press nothing until the ball is dead: the play call, or a still picture.

    The one thing that must NOT happen here is a football key press. A running clock is a live
    play, and the pause menu's absence of SUPER SIM is how we know we paused inside it (JR).
    The gate is the game state, not the clock: Windows OCR returns no scorebug clock on the real
    play-call frames, so a clock-only gate always ran its full timeout (M-1284 M2). A play call
    or pre-snap frame is the dead ball itself; otherwise two equal frame hashes mean the picture
    stopped changing, which is what a dead ball looks like. A penalty is NOT a dead ball
    (SKILL.md:97: the clock is stopped during one and the row is still missing).
    Returns the screen it settled on; a picture that never settles is not fatal — the caller
    re-pauses and the retry decides.
    """
    frame, screen = pilot.look()
    if screen == "PAUSE_MENU":
        _pin_highlight(pilot, "RESUME")
        pilot.confirm_on("PAUSE_MENU", "RESUME", wait=2.0)
        frame, screen = pilot.look()
    end = pilot.clock() + timeout
    before = read_game_clock(frame)
    previous = getattr(frame, "hash", None)
    while pilot.clock() < end:
        if sim.ocr_looks_empty(frame):
            pilot.sleep(poll)
            frame, screen = pilot.look()
            before, previous = read_game_clock(frame), getattr(frame, "hash", None)
            continue
        if sim.between_plays(frame):
            return screen
        pilot.sleep(poll)
        frame, screen = pilot.look()
        after = read_game_clock(frame)
        current = getattr(frame, "hash", None)
        if sim.clock_stable(before, after):
            return screen
        if previous is not None and current is not None and current == previous:
            return screen               # the picture stopped changing: the ball is dead
        before, previous = after, current
    return screen


def _supersim_menu(pilot, timeout=SUPERSIM_TIMEOUT):
    """Stand on SUPERSIM_MENU: Escape pauses, then the pause menu's sixth item opens supersim.

    Every in-game frame takes the measured Escape: real play, the receiving kickoff, the play
    call, the animating sim view (SIM_LIVE) and a penalty banner (PENALTY) — M-1284 H1, where the
    last two used to read UNKNOWN and now stopped the run from the `else` branch. The play-mode
    chooser (GAME_PLAY_MODES, Q in the sim view) is a menu: Back closes it and the sim view comes
    back, and no play mode is chosen (PLAY ALL DEFENSE sims across the boundary, M-1267). Nothing
    here presses a football key: JR's control rule (spike S-1) is that an offense drive is simmed,
    never played. The pause menu is pinned from RESUME, because only RESUME's selection border
    reads back.
    """
    frame, screen = pilot.look()
    for _ in range(3):
        if screen == "SUPERSIM_JUMP_FORWARD":
            pilot.press("back", wait=2.0)
            frame, screen = wait_known(pilot, ["SUPERSIM_MENU"], timeout, what="the supersim menu")
            continue
        if screen == "SUPERSIM_MENU":
            return frame
        if screen == "PAUSE_MENU":
            break
        if screen == "GAME_PLAY_MODES":
            pilot.press("back", wait=2.0)
            frame, screen = pilot.look()
            continue
        if screen in IN_PLAY_SCREENS:
            # Real play-call and the receiving kickoff pause with the same measured Escape (F8/F10);
            # GAME_PLAY_CALL is what a super-sim Back actually returns to (2026-11-12). A sim that
            # has not finished yet (SIM_LIVE) and a penalty banner (PENALTY) take it too.
            pilot.press("esc", wait=2.5)
            frame, screen = wait_known(pilot, ["PAUSE_MENU"], PAUSE_TIMEOUT, poll=1.0,
                                       what="the pause menu")
            break
        pilot.stop(f"watch-game: {screen} is neither the game, the pause menu nor the supersim "
                   f"screen; no route is catalogued from it", Stuck)
    else:
        pilot.stop(f"watch-game: still on {screen} after three Backs out of the sim's menus; not "
                   f"pressing another one", Stuck)
    resumes = 0
    while sim.paused_mid_play(pilot.frame):
        # JR (2026-11-13): SUPER SIM only exists BETWEEN plays, so a pause menu without the row
        # means the pause landed during one. Resume, wait for that play to end, pause again —
        # never hunt for the row in a mid-play menu, and never press a football key to fix it.
        if _first_play_not_run(pilot):
            pilot.stop("watch-game: the pause menu has no SUPER SIM row and no play has run yet "
                       "(Q1 at the kickoff clock): SUPER SIM appears after the first snap, and "
                       "this job calls no play of its own; not resuming into a stall", Stuck)
        if resumes >= MIDPLAY_PAUSE_RETRIES:
            pilot.stop(f"watch-game: the pause menu has no SUPER SIM row after {resumes} resumes; "
                       f"the sim only opens between plays", Stuck)
        _wait_dead_ball(pilot)
        pilot.press("esc", wait=2.5)
        frame, screen = wait_known(pilot, ["PAUSE_MENU"], PAUSE_TIMEOUT, poll=1.0,
                                   what="the pause menu")
        resumes += 1
    _pin_highlight(pilot, "SUPER")               # RESUME + 5 Downs (S-1's list)
    pilot.confirm_on("PAUSE_MENU", "SUPER", wait=2.5)
    frame, screen = wait_known(pilot, ["SUPERSIM_MENU", "SUPERSIM_JUMP_FORWARD"], timeout, poll=1.0,
                               what="the supersim screen")
    if screen == "SUPERSIM_JUMP_FORWARD":
        pilot.press("back", wait=2.0)
        frame, screen = wait_known(pilot, ["SUPERSIM_MENU"], timeout, what="the supersim menu")
    return frame


def _wait_sim(pilot, timeout, poll=2.0):
    """Wait out a sim action: (frame, screen) — the sim screen, or where the game came back.

    The sim's own frames read as UNKNOWN, so an unrecognised frame is only reported after
    `timeout`: the caller then reopens the pause menu rather than press a football key.
    """
    end = pilot.clock() + timeout
    with patience(pilot, timeout + 10 * poll, poll):
        while True:
            frame, screen = pilot.look()
            if screen in SIM_SCREENS:
                return frame, screen
            if pilot.clock() >= end:
                return frame, screen
            pilot.sleep(poll)


def _supersim_press(pilot, label, timeout=SUPERSIM_PLAY_TIMEOUT, reopen_menu_on_timeout=True):
    """Confirm one sim control on SUPERSIM_MENU, wait out the sim it runs, and re-open the menu.

    Returns (frame, screen). A sim that hands real play back is not a stop: the pause menu is
    reopened so the recipe keeps simming, and no play is called (JR's control rule).

    `reopen_menu_on_timeout=False` hands the timed-out frame back as it is instead of re-pausing
    to find the menu: a step session's `sim-chunk` has its own 30 s budget, and an Escape plus a
    second `PAUSE_TIMEOUT` after that budget is exactly the block it exists to avoid (audit M6).
    """
    _supersim_menu(pilot)
    _pin_highlight(pilot, label)
    pilot.confirm_on("SUPERSIM_MENU", label, wait=3.0)
    frame, screen = _wait_sim(pilot, timeout)
    if screen not in SIM_SCREENS:
        if not reopen_menu_on_timeout:
            return frame, screen
        frame = _supersim_menu(pilot)
        screen = pilot.screen
    return frame, screen


def _supersim_jump(pilot, label, timeout=SUPERSIM_SIM_TIMEOUT, reopen_menu_on_timeout=True):
    """JUMP FORWARD → `label` (NEXT QUARTER, CHANGE OF POSSESSION, END OF GAME), waited out.

    `reopen_menu_on_timeout=False` is `_supersim_press`'s rule: a caller with its own budget gets
    the frame the timeout landed on, never a re-pause and a second wait (audit M6).
    """
    _supersim_menu(pilot)
    _pin_highlight(pilot, "JUMP FORWARD")
    pilot.confirm_on("SUPERSIM_MENU", "JUMP FORWARD", wait=2.0)
    _, screen = wait_known(pilot, ["SUPERSIM_JUMP_FORWARD"], SUPERSIM_TIMEOUT, poll=1.0,
                           what="the jump-forward menu")
    _pin_highlight(pilot, label)
    pilot.confirm_on("SUPERSIM_JUMP_FORWARD", label, wait=3.0)
    frame, screen = _wait_sim(pilot, timeout)
    if screen not in SIM_SCREENS:
        if not reopen_menu_on_timeout:
            return frame, screen
        frame = _supersim_menu(pilot)
        screen = pilot.screen
    return frame, screen


def _take_one_snap(pilot):
    """JR's control rule: the one football snap this job may take is the last of a quarter.

    Space takes the default play, about a second passes while the line sets, and Space snaps it
    (spike S-1's rule for a real game). Nothing else in this job presses a football key: a drive
    that would need playing is simmed on the supersim screen instead, never called.
    """
    pilot.press("select", _confirm=True, wait=1.0)     # the default play
    pilot.press("select", _confirm=True, wait=1.0)     # the snap


def _sim_quarter(clock):
    """The quarter as an int: 1-4, or 5 for overtime; None when it cannot be read.

    `read_game_clock` returns the string "OT" for overtime, and `int("OT")` raised a bare
    ValueError straight out of `sim_to` (M-1284 H2 C). Overtime sorts after Q4 so a target of 4
    refuses it rather than simming through, and a target of 5 accepts it.
    """
    if not clock:
        return None
    value = clock.get("quarter")
    if isinstance(value, str):
        text = value.strip().upper().replace(".", "")
        if text in ("OT", "OVERTIME"):
            return 5
        value = text
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def sim_to(pilot, quarter, stop_before_s=SIM_STOP_BEFORE_S, progress=None):
    """Press the sim, one step at a time, until the clock is inside `stop_before_s` of `quarter`.

    Returns ``(frame, clock, screen)`` with the run standing in the sim, ready for the caller to
    leave it and take the last snap in live play.

    The crossing rule, fixed in M-1284 H2: a quarter *below* the target is closed with
    `NEXT QUARTER` (the press that is supposed to cross into the target), and a crossing only
    stops the run when the clock lands **past** the target. Before the fix any quarter change
    stopped, so `sim_to(2)` from Q1 could never succeed. A clock already past the target stops at
    once without pressing (a sim cannot go back), an unreadable clock stops instead of reporting
    success, and an "OT" clock is a quarter (5), not a ValueError.

    Inside the target quarter a whole drive (`CHANGE OF POSSESSION`) is only pressed while more
    than `SIM_DRIVE_BUDGET_S` is left: a drive is about two minutes of clock and a 90 s threshold
    suited one play, not a drive (M-1284 E). Inside the last 90 s it is one play per press, and a
    footer that says `SPEED: FAST` stops the run: at FAST one press chained 1:27 to 0:45 (M-1284
    F), which is exactly the boundary this loop exists to protect.
    """
    target = _sim_quarter({"quarter": quarter})
    if target is None:
        pilot.stop(f"watch-game: sim_to needs a quarter (1-4, or 5 for overtime), not {quarter!r}",
                   Forbidden)
    while True:
        frame, screen = pilot.look()
        clock = read_game_clock(frame)
        here = _sim_quarter(clock)
        if here is None:
            pilot.stop("watch-game: the game clock is unreadable, so no sim step can be shown not "
                       "to cross the boundary; not pressing the sim blind", Stuck)
        if here > target:
            pilot.stop(f"watch-game: the clock is already in Q{here}, past the target Q{target}; a "
                       f"sim cannot go back, so this run cannot answer for that boundary", Stuck)
        seconds = int(clock.get("seconds") or 0)
        if here == target and seconds <= int(stop_before_s):
            return frame, clock, screen
        turn = here < target
        if turn:
            step = "coarse"
        else:
            if seconds > SIM_DRIVE_BUDGET_S:
                step = "coarse"
            elif seconds > sim.SMALL_ONLY_S:
                step = "small"          # a whole drive is unsafe here, one play is not
            else:
                step = sim.sim_step_for({"quarter": here, "seconds": seconds}, target, stop_before_s)
        if step == "small" and sim.sim_speed(frame) == "FAST":
            pilot.stop(f"watch-game: the sim footer reads SPEED: FAST with {seconds}s left in "
                       f"Q{here}; one press can chain plays across the boundary, so the sim is "
                       f"not pressed at this speed", Stuck)
        before = clock
        if turn:
            _supersim_jump(pilot, "NEXT QUARTER")
        elif step == "coarse":
            _supersim_jump(pilot, "CHANGE OF POSSESSION")
        else:
            _supersim_press(pilot, "JUMP TO NEXT PLAY", timeout=SUPERSIM_PLAY_TIMEOUT)
        after = read_game_clock(pilot.look()[0])
        after_q = _sim_quarter(after)
        if after is None or after_q is None:
            pilot.stop("watch-game: the clock did not read after a sim step, so it cannot be shown "
                       "that the boundary was not crossed; not pressing the sim again", Stuck)
        if after_q > target:
            pilot.stop(f"watch-game: a sim ran from Q{before['quarter']} {before['seconds']}s into "
                       f"Q{after['quarter']} {after['seconds']}s — the boundary was crossed, so any "
                       f"segment that plays there was skipped and this run cannot answer for it", Stuck)
        if after_q <= _sim_quarter(before) and after["seconds"] > int(before.get("seconds") or 0):
            pilot.stop(f"watch-game: the clock went from Q{before['quarter']} "
                       f"{before['seconds']}s to Q{after['quarter']} {after['seconds']}s — the "
                       f"clock wrapped, so a boundary was crossed and this run cannot answer for "
                       f"it", Stuck)
        if progress is not None:
            progress.update(sim_clock=after)


def _to_halftime(pilot, progress, before_snap=None):
    """D2's recipe (JR, spike S-1): supersim Q1's end, sim Q2 by play, resume under 20 s.

    SUPER SIM → JUMP FORWARD → NEXT QUARTER (stops at the start of Q2) → CHANGE OF POSSESSION
    twice (a drive each) → JUMP TO NEXT PLAY until the clock reads between 1 and 19 s in Q2 →
    Backspace → RESUME → the half's last snap. The clock is the resume cue: 0:00 means the half
    is already over, so the job stops as Stuck rather than resume a play that no longer exists;
    an unreadable or out-of-window clock stops the same way (plan R4). The caller writes its
    ready marker and holds after this returns, so recording is synchronized with the hold.

    `before_snap` (optional) runs immediately before the half's last snap, which is where the
    caller starts its recording: the last play is part of the segment (M-1284 M3).
    """
    _supersim_jump(pilot, "NEXT QUARTER")              # Q1's end: stops at the start of Q2
    # A CHANGE OF POSSESSION sims a whole drive and can run through the half, and a sim that
    # crosses Q2 never plays the show. Only take a drive while the quarter has more than
    # SIM_DRIVE_BUDGET_S left: the 90 s one-play threshold is not a drive budget (M-1284 M1).
    frame, _ = pilot.look()
    for _ in range(HALFTIME_DRIVE_SIMS):
        clock = read_game_clock(pilot.frame)
        if not (clock and _sim_quarter(clock) == 2 and int(clock.get("seconds") or 0) > SIM_DRIVE_BUDGET_S):
            break
        frame, _ = _supersim_jump(pilot, "CHANGE OF POSSESSION")     # one drive
    presses, blind = 0, 0
    while True:
        clock = read_game_clock(frame)
        if clock and clock["quarter"] == 2 and clock["seconds"] == 0:
            pilot.stop("the clock read 0:00 in Q2: the half is already over, so there is no last "
                       "play to resume; not resuming at the wrong moment", Stuck)
        if (clock and clock["quarter"] == 2
                and HALFTIME_MIN_CLOCK <= clock["seconds"] < HALFTIME_WINDOW):
            break
        if clock and clock["quarter"] not in (1, 2):
            pilot.stop(f"the sim reached Q{clock['quarter']} before the clock read under "
                       f"{HALFTIME_WINDOW}s in Q2: not resuming the half at the wrong moment", Stuck)
        blind = blind + 1 if clock is None else 0
        if blind >= HALFTIME_BLIND_READS:
            pilot.stop(f"the game clock didn't read on {blind} supersim frames: not resuming the half "
                       f"at the wrong moment", Stuck)
        presses += 1
        if presses > HALFTIME_MAX_PLAY_PRESSES:
            pilot.stop(f"{presses} JUMP TO NEXT PLAY presses and the clock never read under "
                       f"{HALFTIME_WINDOW}s in Q2: not resuming the half at the wrong moment", Stuck)
        frame, _ = _supersim_press(pilot, "JUMP TO NEXT PLAY", timeout=SUPERSIM_PLAY_TIMEOUT)
        progress.update(halftime_presses=presses)
    progress.update(halftime_presses=presses, halftime_clock=clock)
    # MEASURED 2026-11-12: Back from the sim screen returns to the offensive play call, not the
    # pause menu (live_quit_prepare). Recognise both landings; never wait for Pause forever and
    # never confirm a RESUME that the measured route does not show (F10).
    landing = _return_from_supersim(pilot)
    if landing == "PAUSE_MENU":
        _pin_highlight(pilot, "RESUME")
        pilot.confirm_on("PAUSE_MENU", "RESUME", wait=3.0)
    elif landing != "GAME_PLAY_CALL":
        pilot.stop(f"watch-game: leaving super-sim landed on {landing}, not the measured play call "
                   f"or pause menu; not resuming a half from an unmeasured screen", Stuck)
    # Re-read the real clock immediately before the only allowed last-play snap: the transition
    # burns game clock, so the 1..19 s Q2 window must still hold at this instant (F10/R4).
    clock = read_game_clock(pilot.look()[0])
    if not (clock and clock["quarter"] == 2
            and HALFTIME_MIN_CLOCK <= clock["seconds"] < HALFTIME_WINDOW):
        pilot.stop(f"watch-game: the clock read {clock!r} after leaving super-sim; only a live Q2 "
                   f"clock of {HALFTIME_MIN_CLOCK}-{HALFTIME_WINDOW - 1}s may take the half's last "
                   f"play, so no snap is pressed", Stuck)
    if before_snap is not None:
        before_snap()
    _take_one_snap(pilot)                              # the half's last play
    # One look after the snap so the ready marker names what is actually on screen at the hold
    # (the auditor's F1: the pre-snap screen was reported). The show itself is still not
    # observed here, and the marker says show_observed: false.
    _, screen = pilot.look()
    return screen, clock


def _quit_game(pilot, save=None):
    """Leave a live game: Escape → the pause menu's QUIT GAME → the measured EXIT GAME modal.

    JR (2026-11-12): a `CAREER-TUNE-*` clone may have its game quit, because leaving a mod check
    sitting in a live game was worse. QUIT GAME is added to the pilot's policy for THIS RUN only,
    exactly as PLAY SEASON GAME is: the catalog's `PAUSE_MENU.confirm_ok` still allows RESUME and
    SUPER alone, so no other job can reach the label. The modal that follows is the MEASURED
    EXIT GAME dialog (F11), and its only allowed affirmative is YES - EXIT TO MENU; the landing
    after that choice is still unmeasured, so the job reports where it lands and, when it is
    still a loaded franchise hub, finishes with the existing safe TUNE quit.
    """
    screen = _return_from_supersim(pilot)
    if screen != "PAUSE_MENU":
        _pause(pilot)                                  # measured Escape recovery from play-call
    pilot.policy.setdefault("PAUSE_MENU", [])
    if "QUIT GAME" not in pilot.policy["PAUSE_MENU"]:
        pilot.policy["PAUSE_MENU"].append("QUIT GAME")
    _pin_highlight(pilot, "QUIT GAME")
    pilot.confirm_on("PAUSE_MENU", "QUIT GAME", wait=3.0)
    _, screen = _wait_quit_landing(pilot)
    if screen == "QUIT_GAME_CONFIRM":
        _confirm_quit_game(pilot)
        _, screen = wait_known(pilot, ["FRANCHISE_LIST", *HUBS, "FRANCHISE_LANDING", "MAIN_MENU"],
                               LEAVE_TIMEOUT, poll=1.0,
                               what="the landing after YES - EXIT TO MENU")
        if screen in HUBS:
            # EXIT TO MENU can leave the franchise loaded on a hub; finish with the existing
            # safe TUNE quit rather than assuming it reached CURRENT FRANCHISES (F11).
            _quit_now(pilot, franchise=save, allow_quit=False)
            screen = "FRANCHISE_LIST"
    return screen


def _return_from_supersim(pilot, timeout=SUPERSIM_TIMEOUT):
    """Back out of the super-sim screens and report the measured landing.

    MEASURED 2026-11-12 (live_quit_prepare): Back on SUPERSIM_MENU returns to the offensive
    play call (GAME_PLAY_CALL), not the pause menu. The jump-forward modal still backs out to
    the sim menu first. A pause landing is also accepted for a variant that shows it; anything
    else is returned as-is so the caller can stop rather than press into it.
    """
    for _ in range(2):
        if pilot.screen == "SUPERSIM_JUMP_FORWARD":
            pilot.press("back", wait=2.0)
            _, screen = wait_known(pilot, ["SUPERSIM_MENU", "GAME_PLAY_CALL", "PAUSE_MENU"],
                                   timeout, poll=1.0, what="the screen behind the jump-forward modal")
            if screen != "SUPERSIM_MENU":
                return screen
            continue
        if pilot.screen == "SUPERSIM_MENU":
            pilot.press("back", wait=2.5)
            _, screen = wait_known(pilot, ["GAME_PLAY_CALL", "PAUSE_MENU"], timeout, poll=1.0,
                                   what="the measured return from super-sim")
            return screen
        return pilot.screen
    return pilot.screen


def _pause(pilot, tries=3, wait=PAUSE_TIMEOUT, poll=1.0):
    """Reach PAUSE_MENU with Escape, a bounded number of times.

    Real play does not run itself (spike S-1): a hold that outlasts the play clock ends on a
    delay-of-game penalty dialog whose border does not read, and the first Escape dismisses it,
    so Escape is tried again — but only that many times, and then the run stops rather than press
    into a screen nobody has seen.
    """
    with patience(pilot, tries * (wait + 10 * poll), poll):
        for _ in range(tries):
            _, screen = pilot.look()
            if screen == "PAUSE_MENU":
                return
            pilot.press("esc", wait=2.5)
            end = pilot.clock() + wait
            while True:
                _, screen = pilot.look()
                if screen == "PAUSE_MENU":
                    return
                if screen not in LOADING_SCREENS or pilot.clock() >= end:
                    break
                pilot.sleep(poll)
    pilot.stop(f"watch-game: Escape didn't reach the pause menu ({pilot.screen}) in {tries} tries; "
               f"not pressing again", Stuck)


def _wait_quit_landing(pilot, timeout=LEAVE_TIMEOUT, poll=1.0):
    """Where QUIT GAME lands: the measured EXIT GAME modal, or the list when there is no dialog.

    A loading frame (UNKNOWN) is waited out; any other screen is a Stuck — catalogued or not —
    because the game is left exactly once and a screen nobody has seen is a report, not a second
    blind press. The modal is the measured EXIT GAME / ARE YOU SURE / YES - EXIT TO MENU screen
    (F11), not the pause menu's QUIT GAME tooltip, which classifies as PAUSE_MENU.
    """
    end = pilot.clock() + timeout
    with patience(pilot, timeout + 10 * poll, poll):
        while True:
            frame, screen = pilot.look()
            if screen in ("QUIT_GAME_CONFIRM", "FRANCHISE_LIST"):
                return frame, screen
            if screen not in LOADING_SCREENS or pilot.clock() >= end:
                pilot.stop(f"watch-game: QUIT GAME landed on {screen}, not the quit-game confirmation "
                           f"or the franchise list: not pressing again (add the screen to the catalog "
                           f"and re-run)", Stuck)
            pilot.sleep(poll)


def _cancel_shaped(label):
    """True for a label that rejects, backs out of or destroys something (CANCEL, NO, ...)."""
    return bool(set(norm(label).replace("-", " ").split()) & set(CANCEL_WORDS))


def _destructive_shape(label):
    """True for a label a game-quit workflow must never confirm (cancel/no/back/delete/trade,
    or EXIT TO DESKTOP: the per-run TUNE quit may only choose YES - EXIT TO MENU, F11)."""
    tokens = set(norm(label).replace("-", " ").split())
    return bool(tokens & set(CANCEL_WORDS)) or "DESKTOP" in tokens


def _confirm_quit_game(pilot):
    """Leave through the measured EXIT GAME modal: its one allowed label, never a destructive one.

    The catalog decides which labels are affirmative (`QUIT_GAME_CONFIRM.confirm_ok` = YES -
    EXIT TO MENU); `forbidden_confirm` means only this job's policy can press it, and the policy
    is given that one label only. A modal whose allowed labels all look like cancel/no/back/
    delete/trade or EXIT TO DESKTOP stops the run rather than pick one. The selection is read by
    containment, so a missing selected NO can never authorize its neighbouring YES - EXIT TO
    MENU row: the guard moves the selection and re-reads it before Space (F9/F11).
    """
    if pilot.screen != "QUIT_GAME_CONFIRM":
        pilot.look()
    allowed = [label for label in (pilot.spec("QUIT_GAME_CONFIRM").get("confirm_ok") or [])
               if not _destructive_shape(label)]
    if not allowed:
        pilot.stop("watch-game: the quit-game confirmation's allowed labels all look like "
                   "cancel/no/back/delete/trade/desktop; not choosing one", Stuck)
    pilot.policy.setdefault("QUIT_GAME_CONFIRM", [])
    for label in allowed:
        if label not in pilot.policy["QUIT_GAME_CONFIRM"]:
            pilot.policy["QUIT_GAME_CONFIRM"].append(label)
    label = allowed[0]
    _pin_highlight(pilot, label)
    pilot.confirm_on("QUIT_GAME_CONFIRM", label, wait=3.0)


def _leave_franchise(pilot, save):
    """Leave the franchise: `advance`'s quit path outside a game, the pause menu's QUIT GAME in one.

    JR (2026-11-12, M-0673/M-0675): `watch-game` may quit a live game on a CAREER-TUNE-* clone.
    Outside a football game the catalogued route to CURRENT FRANCHISES is `advance`'s own quit
    (`_quit_now`, i.e. `goto("FRANCHISE_LIST")`, which the quit guard allows for a TUNE-* tile).
    Inside one the only exit is the pause menu's QUIT GAME (`_quit_game`), confirmed through the
    pilot's policy for this run and followed by its own confirmation dialog.
    """
    if pilot.screen != "FRANCHISE_LIST" and pilot.plan(pilot.screen, "FRANCHISE_LIST") is None:
        screen = _quit_game(pilot, save=save)
        return {"quit": True, "quit_route": "quit-game", "end_screen": screen}
    out = _quit_now(pilot, franchise=save, allow_quit=False)
    return {"quit": bool(out.get("quit")), "quit_route": "route",
            "end_screen": out.get("screen") or pilot.screen}


@job("watch-game")
def watch_game(pilot, save=None, franchise=None, to="kickoff", hold_seconds=60, pack=None, watcher=None,
               folder=None, progress=None, quit=True, ready_token=None, record_seconds=None,
               allow_changed_save=False, save_shas=None):
    """Start a CAREER-TUNE-* season game, then hold still while a caller records the screen.

    The one pilot job allowed to start a game (VISUAL_MOD_CHECK_PLAN.md 2.5). `to="kickoff"`
    presses PLAY SEASON GAME, walks the pregame (an unlabelled SELECT pivot, READY, a ~61 s
    intro), holds Space 1.5 s to kick, then presses NOTHING for `hold_seconds` and reports the
    screen it ended on. `to="halftime"` then walks D2's supersim recipe (`_to_halftime`), takes
    the half's last snap and holds through the halftime show. `to="supersim"` kicks off, opens
    the pause menu's SUPER SIM screen and holds on it. The clock, not a timer, is the resume cue
    (plan R4). Immediately before any hold the job writes `ready.json` (see `_write_ready`) with
    the cue anchor, route, screen, clock, hold deadline, pid and the caller's `--ready-token`.

    It never calls a play of its own: every control between the kickoff and the half's last play
    is a supersim control (`_take_one_snap` is the only football key press). HUB_GAMEDAY's
    confirm_ok still allows ADVANCE WEEK alone — PLAY SEASON GAME goes through the pilot's
    policy for this run, as the spike's guard did. `pack` is recorded for the report; Madden is
    launched by the `launch` job.

    Leaving: `quit` quits the franchise through `_quit_now(..., allow_quit=False)` when a route to
    the franchise list exists, and through the pause menu's own QUIT GAME (`_quit_game`) when the
    segment ended in a live game — a TUNE-* clone may have its game quit (JR, 2026-11-12). The
    result reports which way it left (`quit_route`: "route" or "quit-game"); `written` compares the
    saves folder's mtimes before and after, i.e. whether `<save>-AUTOSAVE` appeared (S-1: quitting
    writes it).


    A `CAREER-TUNE-*` clone whose sha256 changed since its last recorded run is refused with both
    hashes named before anything is launched or pressed (`--allow-changed-save` overrides, and
    the receipt says so; MADDEN_PILOT.md §5.9).
    """
    if not save or not str(save).upper().startswith(TUNE_SAVE_PREFIX) or not _valid_save_name(save):
        return _refuse(f"only {TUNE_SAVE_PREFIX}* saves are watched, not {save!r}", save=save)
    if franchise:
        why = franchise_refusal(save, franchise, verb="watched")
        if why:
            return _refuse(why, save=save)
    target = " ".join(str(to or "").strip().lower().replace("_", "-").split())
    if target not in WATCH_TARGETS:
        return _refuse(f"--to must be {' or '.join(WATCH_TARGETS)}, not {to!r}", save=save)
    try:
        hold = int(hold_seconds)
        whole = float(hold_seconds) == hold
    except (TypeError, ValueError):
        return _refuse(f"--hold-seconds must be a whole number of seconds, not {hold_seconds!r}", save=save)
    if not whole:
        return _refuse(f"--hold-seconds must be whole seconds, not {hold_seconds!r}", save=save)
    if not 1 <= hold <= WATCH_MAX_HOLD:
        return _refuse(f"--hold-seconds {hold} is outside 1-{WATCH_MAX_HOLD}", save=save)
    why = _record_seconds_refusal(record_seconds)
    if why:
        return _refuse(why, save=save)
    from tools.madden_pilot import capture
    if record_seconds and capture.used(Path(pilot.run_dir) / "clips"):
        return _refuse(f"--record-seconds: {pilot.run_dir}/clips already holds a capture; use a "
                       f"fresh --run-dir", save=save)
    if (watcher or watcher_running)():
        return _refuse("pipeline.watch_save is running: stop it first (a clone keeps the real "
                       "franchise's LeagueID, so the watcher would ingest it)", save=save)
    folder = Path(folder) if folder else saves_dir()
    recovered, park_why = recover_park(folder, watch=watcher, dry_run=getattr(pilot, "dry_run", False))
    if park_why:
        return _refuse(park_why, save=save)
    save_path, auto_path = folder / save, folder / f"{save}-AUTOSAVE"
    if folder.is_dir() and not save_path.is_file() and not getattr(pilot, "dry_run", False):
        return _refuse(f"no save {save} in {folder} (clone-save first)", save=save)
    # The clone's sha guard (JR 2026-11-19, M-2113 decision 7): a game on a clone another writer
    # changed is refused before the load, the kickoff or any key.
    sha_why = _guard_clone_sha(pilot, save, save_path, save_shas=save_shas,
                               allow_changed_save=allow_changed_save)
    if sha_why:
        return sha_why
    before = {"save": _mtime(save_path), "autosave": _mtime(auto_path)}
    tile = tile_name(save)
    progress.update(save=save, to=target, pack=pack, hold_seconds=hold, route=target)
    tile_verified = False
    if franchise:
        # P8-12 F3: the tile the pilot confirmed loading is checked against the named one — the
        # read it already has. watch-game makes no hub-header read of its own before it presses
        # PLAY SEASON GAME (it goes straight to `_start_game`), so the save-side half is left to
        # the load path and to `advance`, which do read one.
        tile_verified = bool(_verify_loaded_tile(pilot, franchise, doing="watch"))
        pilot.loaded_franchise = norm(tile_name(franchise))
    else:
        _load_franchise(pilot, tile, save=save, folder=folder)
    _, how = _start_game(pilot)
    route = "kickoff"
    recorded = None
    take = None
    try:
        if target == "kickoff":
            if how != "kicking":
                pilot.stop("watch-game: this game started on the receiving side and its kickoff view "
                           "was already gone (the CPU kicks and Madden advances on its own); there is "
                           "no kicking kickoff screen to record, so nothing is recorded", Stuck)
            clock = read_game_clock(pilot.frame)
        elif target == "supersim":
            _supersim_menu(pilot)
            route = "supersim"
            clock = read_game_clock(pilot.frame)
        else:
            # The half's last snap is part of the segment, so the recorder starts just before it
            # (M-1284 M3: it used to start after the snap and lost the last play).
            started: dict = {}

            def _before_snap():
                started["holder"] = _record_during_hold(pilot, record_seconds, hold)

            _, clock = _to_halftime(pilot, progress,
                                   before_snap=_before_snap if record_seconds else None)
            recorded = started.get("holder")
            route = "supersim"
        _write_ready(pilot, save, target, hold, clock, ready_token=ready_token,
                     started=progress.get("started"))
        if recorded is None:
            recorded = _record_during_hold(pilot, record_seconds, hold)
        screen = _hold(pilot, hold)
    finally:
        # A PilotStop or a Ctrl-C inside the hold must still stop the capture and leave the
        # record block in result.json; a leaked thread recorded until the process exited
        # (M-1284 M3).
        if recorded is not None:
            recorded["stop"].set()
            recorded["thread"].join(timeout=60)
            take = recorded["box"].get("result")
            progress.update(record=take)
    progress.update(route=route, end_screen=screen, clock=clock)
    loaded = pilot.loaded_franchise
    leaving = {"quit": False, "end_screen": screen}
    if quit:
        leaving = _leave_franchise(pilot, save)
    after = {"save": _mtime(save_path), "autosave": _mtime(auto_path)}
    written = {k: (after[k] is not None and after[k] != before[k]) for k in after}
    result = {"status": "ok", "save": save, "franchise": loaded, "to": target,
              "route": route, "hold_seconds": hold, "pack": pack, "clock": clock, "record": take,
              "save_path": str(save_path), "autosave_path": str(auto_path),
              "written": written, "autosave_written": written["autosave"],
              "park_recovery": recovered, **leaving}
    if franchise:
        result["franchise_verified"] = tile_verified
    return result


# ------------------------------------------------------------------------------- boot-game
BOOT_TARGETS = ("pregame", "kickoff")     # where P8-12 hands JR the controls
BOOT_GAME_TIMEOUT = 180                   # seconds for the game-start chain (GAMEDAY -> the target)
HANDBACK_FILE = "handback.json"           # boot-game's one ending file (instead of stop.json)

# What JR does next, per screen a hand-back can leave him on. Guidance only: the pilot's last
# key is always a menu one, so every one of these is a state he can play from.
HANDBACK_NEXT = {
    "GAME_PREGAME_PIVOT": "press Space once to open the readiness screen, then Space on READY",
    "GAME_PREGAME_PRIMETIME": ("press Space once to open the readiness screen, then Space on READY "
                               "(do NOT press Back: on this card it sims the game in memory, "
                               "M-1801)"),
    "GAME_PREGAME_READY": "press Space on READY to start the intro, then kick off yourself",
    "GAME_KICKOFF": "hold Space about 1.5 s to kick off",
    "GAME_KICKOFF_RECEIVE": ("the CPU kicks on its own, but the play clock is running here: pick a "
                             "return (LEFT/MIDDLE/RIGHT) or press nothing and Madden's default "
                             "return runs"),
    "GAME_PLAY_CALL": "call your first play",
    "HUB_GAMEDAY": "press PLAY SEASON GAME yourself",
    "RESUME_GAME_PROMPT": ("choose RESUME to continue the game it left unfinished, or DELETE to "
                           "discard it; the pilot presses neither"),
    "EA_MUSIC": "Back closes the EA TRAX music menu, then Space takes the account notice",
}


def _boot_target(to):
    target = " ".join(str(to or "").strip().lower().replace("_", "-").split())
    if target not in BOOT_TARGETS:
        raise ValueError(f"--to must be {' or '.join(BOOT_TARGETS)}, not {to!r}")
    return target


def _handback_next(screen):
    if screen is None:
        return ("the pilot stopped before it could read a screen: take over from Madden and read "
                "the reason above (there is no frame image to go by)")
    return HANDBACK_NEXT.get(screen) or (
        "the pilot pressed nothing more; take over from the screen in the screenshot")


# A stepped job's `--auto` hand-back (M-1349 MED-6) must not borrow boot-game's advice: "press
# PLAY SEASON GAME yourself" is wrong for `advance` (which must never start a game) and "call
# your first play" is wrong for `watch-game`. It names no football action at all.
_STEP_HANDBACK_NEXT = ("the pilot pressed nothing more; take over from the screen in the "
                       "screenshot (this stepped run dir is the record)")


def _boot_handback(pilot, error, **extra):
    """The job's designed ending when it cannot reach the target: hand control back to JR.

    A timeout (Stuck) or an unrecognised screen (Unknown) is not a crash for boot-game: the run
    stops pressing, writes run_dir/handback.json (the pilot's stop.json describes the same event,
    so it is folded in and removed), and lets the caller report `handback` while JR plays from
    whatever is on screen. Safety stops (`Forbidden`, or a `Stuck` marked `safety`) are not
    handed back — they still stop.

    `next_text` overrides the per-screen guidance (a stepped job's `--auto` hand-back passes a
    neutral line, because HANDBACK_NEXT is boot-game's advice to JR).
    """
    next_text = extra.pop("next_text", None)
    screen = error.info.get("screen") or error.info.get("last_known")
    kind = error.kind
    if str(error.reason or "").startswith("driver failed"):
        # F7: a failed window/OCR driver is not a game screen; say which it was.
        kind = "Driver"
    payload = {
        "status": "handback", **extra,
        "machine": pilot_machine(pilot),
        "kind": kind, "reason": error.reason,
        "screen": error.info.get("screen"), "last_known": error.info.get("last_known"),
        "screenshot": error.info.get("screenshot"), "step": error.info.get("step"),
        "next": next_text or _handback_next(screen),
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    diagnosis = error.info.get("launch_diagnosis")
    if diagnosis:
        # The launch never got a window and EA's own log said why (M-1783): read-only, and present
        # only when the logs could be read at all.
        payload["launch_diagnosis"] = diagnosis
    started_stall = error.info.get("launch_stall")
    if started_stall:
        # A live manager that is waiting on a prompt is a launch JR can finish by approving it
        # (M-1838): the hand-back says which permission, not "take over from the screen". A stall
        # also records `applied: null` — nothing was proven applied — so the receipt never reads
        # as a completed apply (MADDEN_FAILURES.md §6 item 3).
        payload["launch_stall"] = started_stall
        payload["next"] = started_stall.get("next") or payload["next"]
        payload.setdefault("applied", None)
        payload.setdefault("applied_verified", False)
    load_stall = error.info.get("load_stall")
    if load_stall:
        # The game got its window and then sat on one unchanged frame (M-1865 Scope C): the
        # hand-back names the screen and the signature instead of "check the screenshot".
        payload["load_stall"] = load_stall
        payload["next"] = load_stall.get("next") or payload["next"]
    cover = error.info.get("cover")
    if cover:
        # The frame is another window's picture, not Madden's (M-1905 FINDING 1, builder-46):
        # the hand-back names that window and what to do about it, and says so in its own block
        # so nothing downstream can read the frame as load art or as a screen.
        payload["cover"] = cover
        payload["next"] = cover.get("next") or payload["next"]
    if getattr(pilot, "back_recoveries", None):
        # The Backs a run spent, and the advance's week read and branch (JR M-3116 point 4): the
        # hand-back deletes `stop.json` below, which was the only file that carried the Backs, so
        # the payload has to hold them (M-3137 N5).
        payload["back_recoveries"] = pilot.back_recoveries
    if getattr(pilot, "week_recoveries", None):
        payload["week_recoveries"] = pilot.week_recoveries
    Path(pilot.run_dir).mkdir(parents=True, exist_ok=True)
    (Path(pilot.run_dir) / HANDBACK_FILE).write_text(json.dumps(payload, indent=1, default=str))
    (Path(pilot.run_dir) / "stop.json").unlink(missing_ok=True)
    return payload


_KICKOFF_FALLBACK_SCREENS = ("GAME_KICKOFF", "GAME_KICKOFF_RECEIVE", "GAME_PLAY_CALL")
_EA_WIPE_RE = re.compile(r"\b(?:EA\s*SPORTS?|EASPORTS|SPORTS?|MADDEN(?:\s*NFL)?(?:\s*27)?)\b")


def _frame_color_stats(png):
    """Return `(blue_ratio, dark_ratio)` over a downscaled RGB sample of `png`, or None."""
    if not png:
        return None
    try:
        from PIL import Image
        with Image.open(png) as opened:
            raw = opened.convert("RGB").resize((32, 18)).tobytes()
    except OSError:
        return None
    n = len(raw) // 3
    if not n:
        return None
    blue = dark = 0
    for i in range(0, len(raw), 3):
        r, g, b = raw[i], raw[i + 1], raw[i + 2]
        if b > r + 40 and b > g + 20:
            blue += 1
        if max(r, g, b) < 25:
            dark += 1
    return blue / n, dark / n


def _is_wipe_or_blank(frame):
    """True while an UNKNOWN frame after READY is still the EA loading wipe or a black fade."""
    if frame is None:
        return True
    stats = _frame_color_stats(getattr(frame, "png", None))
    if stats is not None:
        blue_ratio, dark_ratio = stats
        if blue_ratio >= 0.55:
            return True
        if dark_ratio >= 0.90 and not frame.lines:
            return True
        return False
    # No PNG (dry-run ScriptedMadden / headless Frame): blank lines (`LOADING`) and wipe OCR stay
    # transient; real opening-graphics text stops immediately.
    if not frame.lines:
        return True
    return any(_EA_WIPE_RE.search(ln) for ln in getattr(frame, "_norm_lines", ()))


def _wait_opening_graphics(pilot, timeout=BOOT_INTRO_TIMEOUT, poll=2.0):
    """Wait after READY for the first opening-graphics frame (or kickoff if graphics skipped).

    Skips lingering GAME_PREGAME_READY frames, the blue EA SPORTS / MADDEN 27 loading wipe, and
    all-black transition frames; returns `(frame, screen, opening_graphics)` on the first
    opening-graphics frame (`screen == UNKNOWN`) or on `_KICKOFF_FALLBACK_SCREENS` (D29 Q2).
    """
    end = pilot.clock() + timeout
    with patience(pilot, timeout + 10 * poll, poll):
        while True:
            frame, screen = pilot.look()
            if screen in _KICKOFF_FALLBACK_SCREENS:
                return frame, screen, False
            if screen == UNKNOWN and not _is_wipe_or_blank(frame):
                return frame, screen, True
            if pilot.clock() >= end:
                if screen in IN_PLAY_SCREENS:
                    pilot.stop(
                        f"screen still unrecognised after {timeout}s waiting for the opening graphics",
                        Unknown,
                    )
                pilot.stop(
                    f"waited {timeout}s for the opening graphics, still on {screen}",
                    Stuck,
                )
            pilot.sleep(poll)


@job("boot-game")
def boot_game(pilot, save=None, pack=DEFAULT_PACK, to="pregame", franchise=None, managed=False,
              folder=None, progress=None, launch=True, timeout=BOOT_GAME_TIMEOUT,
              launch_timeout=LAUNCH_TIMEOUT, watcher=None, run=None, madden_running=None,
              manager_running=None, park=False, launch_grace=MANAGER_EXIT_GRACE,
              launch_stall=LAUNCH_STALL, load_stall=LOAD_STALL, preflight=True, preflight_state=None,
              direct_exe=None, packs=None, allow_changed_save=False, save_shas=None,
              keep_splash=False):
    """Boot straight into the user's game: launch → franchise → GAMEDAY → pregame, then hand back.

    V2_MASTER_PLAN §8 route 2 (CLOSE_OUT_CHECKLIST P8-12): Madden is driven only through the
    catalogued screens and guarded key presses, and the user never touches Madden's menus. The
    route is `launch` (cold boot to a menu) → the save's own tile on CURRENT FRANCHISES → the
    saved franchise's hub (checked against the save's own week) → GAMEDAY → PLAY SEASON GAME →
    the pregame pivot. `--to pregame` (default) stops on the readiness screen (`READY`), the
    first static pregame frame; `--to kickoff` also confirms READY, waits out the blue
    EA SPORTS / MADDEN 27 loading wipe, and stops on the very first opening-graphics frame (or on
    GAME_KICKOFF / GAME_KICKOFF_RECEIVE / GAME_PLAY_CALL if visible graphics are skipped, D29 Q2).

    **It never makes a football call.** Its last key is a menu one (the pivot's SELECT, or READY
    for `--to kickoff`); it never kicks off, calls a play or snaps the ball. The kickoff's 1.5 s
    Space hold belongs to `watch-game` (and to JR here).

    **Screen checks** are recorded in `result.json`'s `screen_checks`: the cold boot landed on a
    menu, the tile loaded, the hub is a regular-season game week that matches the save, and the
    game opened on the pivot. Any earlier screen (bye week, offseason, a hub reading a different
    week than the save) stops before PLAY SEASON GAME.

    **Parking the other saves (`--park-saves`, opt-in):** before launching, every entry in the
    saves folder except this save and its autosave is moved into the sibling `Mu Saves Parked/
    <timestamp>/` with a JSON manifest, so CURRENT FRANCHISES has one save to load (`park_saves`).
    The load then reads the one tile's name instead of searching for it (`_sole_tile_load`), and
    the saves are moved back in a `finally` on every path — ok, hand-back, refusal, exception
    (`_finish_park`). A park an earlier run left behind is restored first, flag or no flag
    (`recover_park`). A crash leaves the saves parked: `python3 -m tools.madden_pilot restore-saves`.

    **Hand-back to JR:** a timeout or an unrecognised screen does not stop the run as a failure.
    It writes `run_dir/handback.json` (where the pilot stopped, the screenshot, and what JR does
    next on that screen) and reports `status: "handback"`, leaving Madden exactly as it is. A
    safety rule still stops — `Forbidden`, or a `Stuck` marked `safety` (the loaded franchise is
    not the one `--franchise`/`--save` names): it keeps `stop.json` and exits 1, because handing
    JR a game the pilot knows is the wrong one is not a hand-over. Callers treat `handback` as
    "JR has it now".

    **`--timeout` caps the pre-READY chain** (D29 Q3, P8-12 F6), GAMEDAY to READY: every
    pre-READY wait takes only what is left of it (`_chain_budget`), no confirm is sent at or after
    the deadline (`_chain_spent`), and a spent budget stops (which reaches JR as the hand-back
    above) instead of running another wait's full allowance. `--to pregame` and `--to kickoff`
    both share the 10 s pre-READY floor, while post-READY opening graphics / intro (`--to kickoff`)
    gets its own fixed `BOOT_INTRO_TIMEOUT` (120 s; measured ~87 s live on 2026-11-14).

    **`--launch-timeout` is the launch half's own budget** (audit-h5 F2), a whole number of seconds
    at least `LAUNCH_MIN_TIMEOUT`: the window and first-menu wait of the cold boot, which a pack
    switch can stretch past the old fixed 300 s while it copies ModData. It is refused before the
    saves folder or the manager when it cannot be met, the same way `launch --timeout` is.
    **`--launch-grace`** (default `MANAGER_EXIT_GRACE`, 60 s) is the short budget after the Mod
    Manager has exited with no Madden window: the manager hands the launch to EA Desktop, so that
    is a dropped launch, and the hand-back names the EA client with EA's own log tail in
    `launch_diagnosis` instead of spending the rest of `--launch-timeout` (M-1783).
    **`--launch-stall`** (default `LAUNCH_STALL`, 240 s) is the manager-alive counterpart
    (M-1838): a manager that is running but has written nothing for that long is waiting on its
    own prompt, most often MMC's elevated symlink step, and the hand-back names the elevation
    instead of waiting out the launch budget.
    **`--load-stall`** (default `LOAD_STALL`, 120 s) hands back when the game's own pre-menu frame
    has not changed for that long (M-1865 Scope C): the window came up and the load is not moving,
    so the hand-back names the screen and the frame's signature (`load_stall` on `handback.json`)
    instead of spending the rest of `--launch-timeout`. **The preflight** (M-1843, `--no-preflight`
    to skip) checks the machine before the saves are parked or anything starts, and its answers
    ride on `result.json` as well as on a refusal.

    **`--direct-exe`** (opt-in; M-1987) runs the launch half on the direct route instead: the
    pack's applied state is proven before a key (manager config, a nonempty `ModData/<pack>` under
    the exe's own install, and `datapath.old` naming that same pack), then the game's own exe is
    started with no `EALauncher`/RTP hand-off (see `launch`). `result.json` records `launch_route`
    (`"direct-exe"` or `"mmc"`), the four launch caps and `launch_start` (`task:<name>`,
    `cmd-start`, `seat-agent`, `direct-exe` or `already-running`; audit-cp M-3037) — on a refusal
    before the launch too — so a direct boot is never read as an MMC launch (and its
    `--launch-grace`/`--launch-stall` have no manager to watch).

    **The EA splash is dismissed after every refusal has passed** (JR 2026-11-19; audit-10 F3): the
    pre-launch clear runs in `_start_madden`, after the preflight and the save and sha guards, so a
    boot that refuses anyway kills nothing; the splash holders are then killed on the first poll of
    the launch's window wait that sees `Madden27.exe`, and `result.json`/`handback.json` carry
    `splash` (found, killed, left, refused). It never fails a boot, and `--keep-splash` suppresses it
    for a run that wants the splash left in place.

    The save class is `sim-season`'s: `CAREER-TUNE-*` always, `CAREER-MU*` with `--managed` only
    (`CAREER-MUBASE` never). `--franchise` means that franchise is already loaded (allowed only for
    `CAREER-TUNE-*`; refused for `CAREER-MU*` per D29 Q1 because a same-week managed save cannot be
    verified in place — load it from the tile instead). The franchise must be the save's own tile,
    and the frame and the save's own header verify it (P8-12 F3): a hub that disagrees with the
    named save, or a franchise the pilot confirmed loading that is not the named tile, is a
    safety stop. The watcher rule is unchanged: stop `pipeline.watch_save` first.


    A `CAREER-TUNE-*` clone whose sha256 changed since its last recorded run is refused with both
    hashes named before anything is launched or pressed (`--allow-changed-save` overrides, and
    the receipt says so; MADDEN_PILOT.md §5.9).
    """
    why = save_name_refusal(save, managed=managed, verb="booted into")
    if why:
        return _refuse(why, save=save)
    try:
        target = _boot_target(to)
    except ValueError as e:
        return _refuse(str(e), save=save)
    if franchise and str(save or "").upper().startswith(MANAGED_SAVE_PREFIX):
        return _refuse(
            f"--franchise cannot be used with a managed save ({save}): boot-game must load it "
            f"from the tile instead (cannot verify which CAREER-MU* save is loaded)",
            save=save,
        )
    if franchise:
        why = franchise_refusal(save, franchise, verb="booted into")
        if why:
            return _refuse(why, save=save)
    if (watcher or watcher_running)():
        return _refuse("pipeline.watch_save is running: stop it first (a clone keeps the real "
                       "franchise's LeagueID, so the watcher would ingest it)", save=save)
    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        return _refuse(f"--timeout must be a whole number of seconds, not {timeout!r}", save=save)
    if timeout < 10:
        return _refuse(f"--timeout {timeout}s is too short for a game start (10 s minimum)", save=save)
    try:
        launch_timeout = int(launch_timeout)
    except (TypeError, ValueError, OverflowError):
        return _refuse(f"--launch-timeout must be a whole number of seconds, not {launch_timeout!r}",
                       save=save)
    if launch_timeout < LAUNCH_MIN_TIMEOUT:
        # audit-h5 F2: the launch half of the chain had no flag and an unvalidated 300 s default,
        # so a pack switch (a ~4.3 GB ModData copy, ~6 min) timed out before the window appeared.
        return _refuse(f"--launch-timeout {launch_timeout}s is too short to start Madden "
                       f"({LAUNCH_MIN_TIMEOUT} s minimum)", save=save)
    launch_grace, why = _launch_grace(launch_grace)
    if why:
        return _refuse(why, save=save)
    launch_stall, why = _launch_stall(launch_stall)
    if why:
        return _refuse(why, save=save)
    load_stall, why = _load_stall(load_stall)
    if why:
        return _refuse(why, save=save)
    folder = Path(folder) if folder else saves_dir()
    # Start-up recovery first (audit A1 MED-1): a crashed run leaves the other saves in
    # `Mu Saves Parked/<timestamp>/`, and the preflight's own `saves` check refuses the requested
    # save when it is one of them ("clone-save first") — before `recover_park` could put it back.
    # `sim-season` and `advance` already recover first; this job now does too.
    dry_run = bool(getattr(pilot, "dry_run", False))
    recovered, why = recover_park(folder, watch=watcher, dry_run=dry_run)
    if why:
        return _refuse(why, save=save, park_recovery=recovered)
    # The pre-launch splash clear is NOT here (audit-10 F3): it runs in `_start_madden`, after this
    # preflight and after the save-missing and clone-sha guards below, so a boot that refuses anyway
    # kills nothing. `--no-launch` starts nothing, so it never reaches the clear at all.
    # The preflight (M-1843): the machine's state is judged before the saves are parked, the
    # manager started or a key pressed, and its answers ride on result.json and on a refusal.
    checked = machine_preflight(pilot, pack=pack, save=save, folder=folder, launching=bool(launch),
                                enabled=preflight, ea_handoff=direct_exe is None,
                                **(preflight_state or {}))
    progress.update(preflight=checked)
    if not checked.get("ok"):
        # The refusal records the requested route and caps even though `_start_madden` never ran
        # (audit-codex P2, M-1995): a refused direct boot is never read as an MMC launch; `splash`
        # rides on every refusal after a clear (audit-10 F4).
        route, caps = _launch_receipt(direct_exe, launch_timeout, launch_grace, launch_stall,
                                      load_stall)
        return _preflight_refusal(checked, save=save, to=target, launch_route=route,
                                  launch_caps=caps, launch_start=None,
                                  direct_exe=None if direct_exe is None else str(direct_exe),
                                  splash=progress.get("splash"))
    save_path, auto_path = folder / save, folder / f"{save}-AUTOSAVE"
    if folder.is_dir() and not save_path.is_file() and not dry_run:
        return _refuse(f"no save {save} in {folder} (clone-save first)", save=save,
                       preflight=checked)
    # The clone's sha guard (JR 2026-11-19, M-2113 decision 7): a clone another writer changed is
    # refused before the saves are parked, the manager starts, or a key is pressed — the launch
    # reads the saves folder, so this runs before all of that.
    sha_why = _guard_clone_sha(pilot, save, save_path, save_shas=save_shas,
                               allow_changed_save=allow_changed_save)
    if sha_why:
        sha_why.update(preflight=checked)
        return sha_why
    tile = tile_name(save)
    if str(save).upper().startswith(MANAGED_SAVE_PREFIX):
        _allow_tile(pilot, tile)          # its own tile on CURRENT FRANCHISES, nothing else
    progress.update(save=save, to=target, pack=pack, managed=bool(managed), franchise=franchise)
    checks = []
    park_info = None
    try:
        if park:
            park_info = park_saves(save, managed=managed, folder=folder, watch=watcher, dry_run=dry_run)
            if not park_info.get("ok"):
                return _refuse(park_info["why"], save=save, park=park_info, preflight=checked)
            checks.append({"check": "park", "moved": len(park_info.get("moved") or []),
                           "park_dir": park_info.get("park_dir")})
        solo_requested = bool(park_info and park_info.get("ok"))
        try:
            if launch:
                screen, argv, refusal = _start_madden(pilot, pack, run, madden_running, manager_running,
                                                      launch_timeout, progress, launch_grace=launch_grace,
                                                      launch_stall=launch_stall, load_stall=load_stall,
                                                      direct_exe=direct_exe, packs=packs,
                                                      keep_splash=keep_splash)
                if refusal:
                    return _refuse(refusal, save=save, command=progress.get("command"),
                                   cwd=progress.get("cwd"), launch_route=progress.get("launch_route"),
                                   launch_caps=progress.get("launch_caps"),
                                   launch_start=progress.get("launch_start"),
                                   direct_exe=progress.get("direct_exe"),
                                   direct_state=progress.get("direct_state"), park=park_info,
                                   splash=progress.get("splash"), preflight=checked)
                already = bool(progress.get("already_running"))
                checks.append({"check": "menu" if already else "cold-boot", "screen": screen,
                               "command": argv, "already_running": already})
            if franchise:
                # P8-12 F3: `--franchise` says a franchise is already open. Keep what the pilot
                # itself knows before the flag overwrites it — the verification below reads that,
                # not the flag.
                asserted = norm(pilot.loaded_franchise or "")
                pilot.loaded_franchise = norm(tile_name(franchise))
                solo = False
            else:
                # A franchise already open with no --franchise reads as a quit-guard Forbidden out
                # of the load's own `goto` (M-1349 F8): name the fix instead of talking about quitting.
                _, pre = pilot.look()
                if pre in HUBS:
                    return _refuse(
                        f"a franchise is already loaded ({pre}): pass --franchise {tile} (or its "
                        f"tile) or quit it first; the pilot pressed nothing", save=save, screen=pre,
                        command=progress.get("command"), launch_route=progress.get("launch_route"),
                        launch_caps=progress.get("launch_caps"), direct_exe=progress.get("direct_exe"),
                        direct_state=progress.get("direct_state"), park=park_info,
                        splash=progress.get("splash"), preflight=checked)
                # the flag is what the load actually did, not that a park ran: a frame the
                # one-tile read cannot vouch for falls back to the walk, and `solo` says so
                solo = _load_franchise(pilot, tile, save=save, folder=folder, solo=solo_requested)
                checks.append({"check": "load", "tile": tile, "screen": pilot.screen,
                               "franchise": pilot.loaded_franchise, "solo": solo})
            head = _week_now(pilot)
            if head is None:
                pilot.stop("boot-game: the hub is on a bye week, so there is no game to boot", Stuck)
            if _week_header_unread(head):
                pilot.stop(f"boot-game: the hub reads {head.get('year')} WEEK but its week digit "
                           f"is unread, so there is no regular-season game week to boot", Stuck)
            if head.get("phase") != "WEEK" or not head.get("week") or not 1 <= int(head["week"]) <= 18:
                pilot.stop(f"boot-game: the franchise is at {head.get('phase')}, not a regular-season "
                           f"game week; there is no game to boot", Stuck)
            # On the load path the tile loads the named save, never a run-ahead autosave
            # (M-3316 LOW-10); _latest_save stays for the in-place --franchise path (M-5254 F2).
            source = _latest_save(save_path, auto_path) if franchise else save_path
            disk = None if dry_run or not source.is_file() else _save_header(source)
            if disk and (disk.get("phase") != "WEEK" or not disk.get("week")):
                # A real save header that is not a regular-season week cannot agree with a WEEK hub:
                # Madden labels preseason weeks "2027. WEEK 1" exactly like a regular-season week, so
                # only the save can tell them apart (M-0963 A2). The old check was skipped entirely
                # when the disk phase was not WEEK, and boot_game then opened the wrong game.
                at = disk.get("phase") or "an unreadable phase"
                if disk.get("phase") == "WEEK":
                    at = "WEEK with no week number"
                pilot.stop(f"boot-game: the hub reads {head.get('year')} WEEK {head['week']} but {save} "
                           f"is at {at}; not starting the wrong game", Stuck)
            if disk:
                # P8-12 F3 (JR's ruling, M-1364 §4): the hub header and the save file must describe
                # the same franchise stop. Read off the frame and the save already in hand, never
                # off the flag, and stop hard (stop.json, exit 1) instead of handing JR the wrong
                # game to play: a hand-back says "take over from here", and here is wrong.
                if franchise:
                    _verify_named_franchise(pilot, save, franchise, head=head, disk=disk, folder=folder,
                                            loaded=asserted, doing="boot")
                else:
                    _verify_loaded(pilot, save, folder, head=head, disk=disk, doing="boot")
            elif franchise:
                # no readable save header to compare: the tile the pilot confirmed is the only
                # truth there is, and it is still checked.
                _verify_loaded_tile(pilot, franchise, loaded=asserted, doing="boot")
            if franchise:
                verified, missing = _franchise_verification(asserted, head, disk)
                entry = {"check": "franchise", "named": tile, "in_place": True,
                         "pilot_loaded": asserted or None,
                         "save_week": (disk or {}).get("week"),
                         "verified": verified}
                if missing:
                    entry["missing"] = missing
                checks.append(entry)
            checks.append({"check": "game-week", "year": head.get("year"), "week": head["week"],
                           "save_week": (disk or {}).get("week")})
            deadline = pilot.clock() + timeout
            # one budget for the whole chain (P8-12 F6): `--timeout` caps GAMEDAY -> the target
            screen = _open_game(pilot, timeout=PREGAME_TIMEOUT, deadline=deadline)
            checks.append({"check": "gameday", "screen": "HUB_GAMEDAY",
                           "highlight": "PLAY SEASON GAME", "opened_on": screen})
            note = None
            clock = None
            if target == "pregame":
                checks.append({"check": "pregame", "screen": screen})
                if screen != "GAME_PREGAME_READY":
                    note = ("the readiness screen was already past when the pilot looked; it pressed "
                            "nothing further")
            else:
                if screen == "GAME_PREGAME_READY":
                    # F6-B: the ready wait can return on its last look at the deadline; READY's
                    # Space used to fire at 120.2 s on a 120 s budget (audit R3). `highlight` moves
                    # the border with a wait per step, so the budget is re-checked after it: only
                    # the confirming Space must stay inside the deadline.
                    _chain_spent(pilot, deadline, "READY")
                    pilot.highlight("READY")
                    _chain_spent(pilot, deadline, "READY")
                    pilot.confirm_on("GAME_PREGAME_READY", "READY", wait=3.0)
                    screen = None
                opening_graphics = False
                if screen is None:
                    # D29 Q2 + Q3: post-READY opening graphics / intro gets its own fixed 120 s
                    # allowance (separate from the pre-READY `--timeout` budget) and stops on the
                    # very first opening-graphics frame once the EA loading wipe clears.
                    _, screen, opening_graphics = _wait_opening_graphics(
                        pilot, timeout=BOOT_INTRO_TIMEOUT, poll=2.0,
                    )
                check = {"check": "kickoff", "screen": screen}
                if opening_graphics:
                    check["opening_graphics"] = True
                checks.append(check)
                clock = read_game_clock(pilot.frame)
                if opening_graphics:
                    note = ("the broadcast opening graphics are playing out of READY (before kickoff); "
                            "take over from here")
                elif screen == "GAME_PLAY_CALL":
                    note = ("the game started on the receiving side and Madden had already advanced "
                            "from the kickoff to the play call; the pilot pressed nothing there")
            progress.update(end_screen=pilot.screen, clock=clock)
            result = {"status": "ok", "save": save, "franchise": pilot.loaded_franchise, "to": target,
                      "pack": pack, "screen": pilot.screen, "clock": clock, "managed": bool(managed),
                      "launched": bool(launch) and not bool(progress.get("already_running")),
                      "already_running": bool(progress.get("already_running")),
                      "launch_route": progress.get("launch_route"),
                      "launch_caps": progress.get("launch_caps"),
                      "launch_start": progress.get("launch_start"),
                      "direct_exe": progress.get("direct_exe"),
                      "direct_state": progress.get("direct_state"),
                      "screen_checks": checks, "handback": False,
                      "football_key": "none: boot-game stops before the kickoff", "park": park_info,
                      "park_recovery": recovered, "splash": progress.get("splash"),
                      "preflight": checked}
            if note:
                result["note"] = note
            return result
        except Forbidden:
            raise
        except PilotStop as error:
            if error.kind == Forbidden.kind or error.info.get("safety"):
                # P8-12 F3: a safety stop (the wrong franchise, a mismatch against the named save)
                # is not a hand-back. `_boot_handback` would fold stop.json into a "take over from
                # here" and exit 2 — i.e. tell JR to play the wrong game. It stays a stop.
                raise
            return _boot_handback(pilot, error, save=save, to=target,
                                  franchise=pilot.loaded_franchise, screen_checks=checks,
                                  park=park_info, splash=progress.get("splash"),
                                  preflight=checked)
    finally:
        if park_info:
            _finish_park(pilot, park_info, folder=folder, watch=watcher)


def _finish_park(pilot, park_info, folder=None, watch=None):
    """Put back every save `--park-saves` moved, and record the outcome in the run dir.

    Runs in boot_game's `finally`, so the saves come back on every path — a hand-back, a refusal
    after the launch, an exception. A restore that fails is never silent: it prints, sends its own
    alert, and names the `restore-saves` command, because Madden cannot see a parked save folder.
    A `handback.json` written earlier in the run is rewritten with the same park block `result.json`
    gets, so the file JR reads says whether the saves came back (audit M-1164 F6)."""
    if park_info.get("moved") and not park_info.get("dry_run"):
        outcome = restore_saves(park_dir=park_info.get("park_dir"), folder=folder, watch=watch)
        park_info["restore"] = outcome
        if not outcome.get("ok"):
            message = (f"SAVES ARE PARKED: {park_info.get('park_dir')} was not restored "
                       f"({outcome.get('why')}); run `{RESTORE_CMD}` before any other PC job")
            print(f"[pilot] {message}", flush=True)
            _send(pilot, message, ok=False)
    try:
        Path(pilot.run_dir).mkdir(parents=True, exist_ok=True)
        (Path(pilot.run_dir) / "park.json").write_text(json.dumps(park_info, indent=1, default=str))
        # The hand-back was written before this `finally` ran, so it carried the park without its
        # restore. Rewrite it with the outcome: the file JR reads must say the saves are back (audit
        # M-1164 F6). `result.json` already carries the same dict, written after this returns.
        handback = Path(pilot.run_dir) / HANDBACK_FILE
        if handback.is_file():
            payload = json.loads(handback.read_text())
            if isinstance(payload, dict):
                payload["park"] = park_info
                handback.write_text(json.dumps(payload, indent=1, default=str))
    except (OSError, ValueError) as exc:
        print(f"[pilot] park record not written: {exc}", flush=True)


# ------------------------------------------------------------------------------- restore-saves
@job("restore-saves")
def restore_saves_job(pilot, park_dir=None, folder=None, watcher=None, dry_run=False,
                      force_live_owner=False, progress=None):
    """Move a parked run's saves back: the crash-recovery half of `boot-game --park-saves`.

    Without `--manifest` the newest unrestored park under the saves folder's sibling
    `Mu Saves Parked/` comes back. `--manifest` takes a park folder or its `manifest.json`. A clean
    folder is a no-op. Nothing is deleted or overwritten, and a conflict refuses the whole restore
    with the file named rather than half-restoring it (the same code path every pilot job's start
    runs through `recover_park`)."""
    info = restore_saves(park_dir=park_dir, folder=folder, watch=watcher, dry_run=dry_run,
                         force_live_owner=force_live_owner)
    if not info.get("ok"):
        return _refuse(info.get("why") or "the park could not be restored", park=info)
    if info.get("dry_run"):
        return {"status": "ok", "dry_run": True, "park_dir": info.get("park_dir"),
                "restored": info.get("restored") or [], "would_restore": len(info.get("restored") or [])}
    return {"status": "ok", "park_dir": info.get("park_dir"), "restored": info.get("restored") or [],
            "counts": info.get("counts"), "verified": info.get("verified"),
            "already": bool(info.get("already")),
            "note": info.get("note") if not info.get("restored") else None}


# ------------------------------------------------------------------------------- catch_up
class _MirrorStore:
    """Reads nfl_mirror_settings and nfl_mirror_weeks for the catch-up job; it never writes.

    One connection with autocommit on, so every SELECT sees the league office's latest commit
    (the watcher writes the mirror rows from another process)."""

    def __init__(self, dsn):
        self.dsn = dsn
        self._conn = None

    def _cur(self):
        if self._conn is None:
            import psycopg
            self._conn = psycopg.connect(self.dsn, autocommit=True)
        return self._conn.cursor()

    def settings(self):
        from engines.nfl_mirror import store
        with self._cur() as cur:
            return store.read_settings(cur)

    def week_status(self, season, week):
        from engines.nfl_mirror import store
        with self._cur() as cur:
            return store.week_status(cur, season, week)

    def close(self):
        if self._conn is not None:
            self._conn.close()
            self._conn = None


def _mirror_dsn(dsn=None):
    """--dsn, else DATABASE_URL (what the watcher and league office use), else the active franchise."""
    target = dsn or os.environ.get("DATABASE_URL")
    if not target:
        from db import franchises
        target = franchises.active_dsn()
    if not target:
        return None
    from engines.nfl_history.store import dsn_for
    return dsn_for(target)


def _fetch_games(season):
    from engines.nfl_mirror import fetch
    files = fetch.fetch_week(season=season)
    return list(fetch.read_rows(files["games"]))


def _mode_reader(season, games_rows=None):
    """mode_for(mu_week) -> real_state.CATCH_UP | LIVE | PRO_BOWL, reading games.csv once.

    The Pro Bowl (Mu week 22) has no real NFL week and no mirror row: it is Madden's own
    progression stop, so the catch-up advances through it deliberately instead of stopping as
    if it were a real live week. Any other week with no real game still reads LIVE."""
    cache = {}
    rows_for = games_rows or (lambda: _fetch_games(season))

    def mode_for(mu_week):
        from engines.nfl_mirror import real_state
        if int(mu_week) == PRO_BOWL_WEEK:
            return PRO_BOWL
        if "games" not in cache:
            cache["games"] = list(rows_for())
        try:
            real_week = real_state.real_week_for(mu_week)
        except ValueError:
            return real_state.LIVE
        return real_state.week_mode(cache["games"], season, real_week)

    return mode_for


def _save_copy(save_path, auto_path):
    """Copy Madden's autosave over the named save after the franchise is closed (as sim_season
    does; never Tab). False when there is nothing newer to copy (or a dry run has no files)."""
    if not save_path.is_file() or not auto_path.is_file():
        return False
    if (_mtime(auto_path) or 0) <= (_mtime(save_path) or 0):
        return False
    replace_with_copy(auto_path, save_path)
    return True


def _wait_written(pilot, mirror, season, week, timeout=CATCH_UP_WRITE_TIMEOUT, poll=CATCH_UP_POLL):
    """Wait for nfl_mirror_weeks to read WRITTEN for `week`; FAILED or the timeout is a stop."""
    end = pilot.clock() + timeout
    while True:
        status = mirror.week_status(season, week)
        if status == "WRITTEN":
            return status
        if status == "FAILED":
            pilot.stop(f"the league office's mirror week {season} week {week} FAILED; it is not written", Stuck)
        if pilot.clock() >= end:
            pilot.stop(f"the league office didn't write mirror {season} week {week} within {timeout}s "
                       f"(status {status or 'no row'}); is pipeline.watch_save still running?", Stuck)
        pilot.sleep(poll)


def _quit_to_menu(pilot, franchise=None):
    """Quit the loaded franchise and back out to the main menu, so the league office's save
    replacement can run and the next load starts from the menu (CURRENT FRANCHISES rebuilds
    only on a fresh entry from there)."""
    _quit_now(pilot, franchise=franchise, allow_quit=True)
    return _leave_to_main_menu(pilot)


@job("catch-up")
def catch_up(pilot, save=None, to_week=None, dsn=None, progress=None, *, watcher=None, folder=None,
             store=None, mode_for=None, week_reader=None, load=None, sim=None, quit_to_menu=None):
    """One week at a time on the real franchise, waiting for the NFL mirror between weeks
    (NFL_WEEKLY_MIRROR_PLAN.md section 2.12).

    Before touching the PC it refuses a CAREER-TUNE-* save, a watcher that isn't running, a
    disabled nfl_mirror_settings and a save whose next week is not CATCH_UP for the real NFL.
    Each loop loads the franchise, sims exactly one week, checks that the save's own week moved
    by exactly one (R4c), quits to the main menu, copies the autosave over the named save, and
    waits for nfl_mirror_weeks to read WRITTEN for the save's new week. It stops at the first
    LIVE week or --to-week, and on a FAILED or never-written mirror week."""
    if not save or not str(save).upper().startswith(CAREER_PREFIX) or \
            str(save).upper().startswith(TUNE_SAVE_PREFIX) or not _valid_save_name(save):
        return _refuse(f"catch-up mirrors the real CAREER-* franchise, never a {TUNE_SAVE_PREFIX}* clone, "
                       f"not {save!r}", save=save)
    if to_week is not None:
        try:
            to_week = int(to_week)
        except (TypeError, ValueError):
            return _refuse(f"--to-week must be a week number, not {to_week!r}", save=save)
        if not 1 <= to_week <= 23:
            return _refuse(f"--to-week {to_week} isn't a Mu week (1-23)", save=save)
    if not (watcher or watcher_running)():
        return _refuse("pipeline.watch_save isn't running: the catch-up waits for its league-office write "
                       "after every week, so start the watcher first (the reverse of sim_season)", save=save)
    # The catalog lets CURRENT FRANCHISES confirm only TUNE-* tiles; the catch-up is the one job
    # allowed the real franchise, so it allows exactly this tile's name for this run (and nothing
    # else: _walk_to_tile still stops on any other tile's border).
    tile = _allow_tile(pilot, tile_name(save))
    folder = Path(folder) if folder else saves_dir()
    recovered, park_why = recover_park(folder, watch=watcher, dry_run=getattr(pilot, "dry_run", False))
    if park_why:
        return _refuse(park_why, save=save)
    save_path, auto_path = folder / save, folder / f"{save}-AUTOSAVE"
    if folder.is_dir() and not save_path.is_file() and not getattr(pilot, "dry_run", False):
        return _refuse(f"no save {save} in {folder}", save=save)
    mirror, own = store, False
    if mirror is None:
        target = _mirror_dsn(dsn)
        if not target:
            return _refuse("no database to read nfl_mirror_settings: pass --dsn, set DATABASE_URL, "
                           "or register the active franchise", save=save)
        mirror, own = _MirrorStore(target), True
    try:
        try:
            settings = mirror.settings()
        except Exception as e:  # noqa: BLE001 - a database that can't answer is a refusal, not a crash
            return _refuse(f"couldn't read nfl_mirror_settings: {e}", save=save)
        if not settings or not settings.get("enabled"):
            return _refuse("nfl_mirror_settings.enabled is false: enable the NFL weekly mirror before a catch-up",
                           save=save)
        season = int(settings.get("season") or CATCH_UP_SEASON)
        reader = week_reader or _save_week
        # The production reader must carry a readable calendar year on every header read; an
        # explicitly injected legacy reader may still return only an int (audit-5 wave-5 R1, M-0565).
        production_reader = week_reader is None or week_reader is _save_week
        mode_of = mode_for or _mode_reader(season)
        try:
            state = _state_from_reader(reader, _latest_save(save_path, auto_path))
        except Exception as e:  # noqa: BLE001
            return _refuse(f"couldn't read {save}'s week: {e}", save=save)
        week = None if state is None else state.get("week")
        if week is None:
            return _refuse(f"couldn't read {save}'s week from the save file; the catch-up needs a "
                           f"regular-season or playoff save", save=save)
        # F1: the save's own calendar year, not just its week. A 2027 save under 2026 settings
        # must refuse before the PC, otherwise it advances the wrong season under the mirror's
        # data. An injected reader may carry no year; only the production reader must be complete.
        if production_reader and state.get("year") is None:
            return _refuse(f"couldn't read {save}'s calendar year from the save file; the catch-up needs "
                           f"it to match nfl_mirror_settings.season {season}", save=save, season=season)
        if _year_mismatch(state, season):
            return _refuse(f"{save} is the {state.get('year')} season, but nfl_mirror_settings.season is "
                           f"{season}: the catch-up only mirrors the settings' season", save=save,
                           week=week, season=season)
        week = int(week)
        try:
            mode = mode_of(week)
        except Exception as e:  # noqa: BLE001 - nflverse down: refuse before the PC
            return _refuse(f"couldn't read the real games for {season} week {week}: {e}", save=save)
        if mode not in ("CATCH_UP", PRO_BOWL):
            return _refuse(f"{season} week {week} is {mode or 'unknown'}, not CATCH_UP for the real NFL: the "
                           f"catch-up starts at the first week whose games are all final", save=save, week=week)
        load = load or (lambda: _load_franchise(pilot, tile, save=save, folder=folder))
        sim = sim or (lambda: _sim_one_week(
            pilot, fingerprint=lambda: _save_stamp(_latest_save(save_path, auto_path))))
        quit_to_menu = quit_to_menu or (lambda: _quit_to_menu(pilot, franchise=save))
        weeks, stopped = 0, None

        def gate_settings(where=""):
            """Re-read nfl_mirror_settings and stop when this week is no longer mirrored.

            Called before the readiness wait and again after it resolves, because `_wait_written`
            can block for minutes: an operator disabling the mirror, moving the season or narrowing
            `last_week` during the wait must stop before the save is loaded or simmed, not one full
            sim later (audit-5 wave-5 R2, M-0565)."""
            try:
                latest = mirror.settings()
            except Exception as e:  # noqa: BLE001
                pilot.stop(f"couldn't re-read nfl_mirror_settings before {season} week {week}{where}: {e}", Stuck)
            if not latest or not latest.get("enabled"):
                pilot.stop(f"nfl_mirror_settings.enabled went false before {season} week {week}{where}: stopping "
                           f"before another unmirrored sim", Stuck)
            latest_season = int(latest.get("season") or CATCH_UP_SEASON)
            if latest_season != season:
                pilot.stop(f"nfl_mirror_settings.season moved to {latest_season} before {season} week {week}{where}: "
                           f"stopping rather than mirror the wrong season", Stuck)
            try:
                last_week = None if latest.get("last_week") is None else int(latest["last_week"])
            except (TypeError, ValueError):
                pilot.stop(f"nfl_mirror_settings.last_week is {latest.get('last_week')!r}, not a week number",
                           Stuck)
            # The week after this sim is the one the league office must write. The Pro Bowl has no
            # row, so only a real week is held to last_week; the next step (to the Super Bowl) is.
            if last_week is not None and week + 1 != PRO_BOWL_WEEK and week + 1 > last_week:
                pilot.stop(f"nfl_mirror_settings last_week is {last_week}: advancing {season} week {week} to "
                           f"week {week + 1} would wait for a mirror_active row it cannot create", Stuck)

        progress.update(save=save, season=season, start_week=week, end_week=week, weeks_simmed=0)
        while True:
            if to_week is not None and week >= to_week:
                stopped = "to-week"
                break
            if weeks >= MAX_CATCH_UP_WEEKS:
                pilot.stop(f"simmed {weeks} weeks without reaching a LIVE week or --to-week", Stuck)
            # F2: re-read the settings and gate this week before touching the PC. An operator's
            # disable between weeks must stop rather than sim an unmirrored roster, and the week
            # about to be simmed must already be WRITTEN (the failure/readiness check the old loop
            # only made for the week after a sim).
            gate_settings()
            if week != PRO_BOWL_WEEK:
                _wait_written(pilot, mirror, season, week, timeout=CATCH_UP_WRITE_TIMEOUT)
            # The wait can be long: the settings that authorised it may have changed while it ran.
            gate_settings(" after the readiness wait")
            load()
            try:
                before_state = _state_from_reader(reader, _latest_save(save_path, auto_path))
            except Exception as e:  # noqa: BLE001
                pilot.stop(f"couldn't read {save}'s week before the sim: {e}", Stuck)
            before = None if before_state is None else before_state.get("week")
            if before != week:
                pilot.stop(f"the save reads week {before}, expected week {week}: refusing to sim the "
                           f"wrong save", Stuck)
            if production_reader and before_state.get("year") is None:
                # R1 (audit-5, M-0565): a header that loses its calendar year on reload must not
                # authorise the sim. The initial read already refuses this; the reload read must too.
                pilot.stop(f"the save reloaded with no readable calendar year, expected {season}: refusing "
                           f"to sim a save whose season cannot be read", Stuck)
            if _year_mismatch(before_state, season):
                pilot.stop(f"the save reloaded as {before_state.get('year')} week {before}, but "
                           f"nfl_mirror_settings.season is {season}: refusing to sim a different season", Stuck)
            sim()
            try:
                after_state = _state_from_reader(reader, _latest_save(save_path, auto_path))
            except Exception as e:  # noqa: BLE001
                pilot.stop(f"couldn't read {save}'s week after the sim: {e}", Stuck)
            after = None if after_state is None else after_state.get("week")
            if after != before + 1:
                pilot.stop(f"one sim moved the save from week {before} to week {after}, not exactly one "
                           f"week; stopping before the league office sees it", Stuck)
            if production_reader and after_state.get("year") is None:
                # R1 (audit-5, M-0565): a post-sim header with no calendar year stops before the
                # quit, the save copy and the acknowledgment, not after them.
                pilot.stop(f"the save carries no readable calendar year after the sim, expected {season}: "
                           f"stopping before the league office sees it", Stuck)
            if _year_mismatch(after_state, season):
                pilot.stop(f"one sim moved the save into the {after_state.get('year')} season, but "
                           f"nfl_mirror_settings.season is {season}: stopping before the league office "
                           f"sees it", Stuck)
            quit_to_menu()
            _save_copy(save_path, auto_path)
            if after == PRO_BOWL_WEEK:
                # F3: Madden's Pro Bowl is a progression stop with no real NFL week and no
                # nfl_mirror_weeks row. Quit/copy above, then advance it deliberately instead of
                # returning None early or waiting out the 15-minute timeout.
                message = (f"catch-up: {season} week {before} simmed, Pro Bowl reached with no mirror "
                           f"row ({weeks + 1} this run)")
            else:
                _wait_written(pilot, mirror, season, after, timeout=CATCH_UP_WRITE_TIMEOUT)
                message = (f"catch-up: {season} week {before} simmed, mirror week {after} written "
                           f"({weeks + 1} this run)")
            weeks += 1
            week = after
            progress.update(weeks_simmed=weeks, end_week=week)
            _send(pilot, message, True)
            mode = mode_of(week)
            if mode not in ("CATCH_UP", PRO_BOWL):
                stopped = "live"
                break
        progress.update(stopped_because=stopped)
        return {"status": "ok", "save": save, "season": season, "start_week": progress.get("start_week"),
                "end_week": week, "weeks_simmed": weeks, "stopped_because": stopped, "to_week": to_week,
                "park_recovery": recovered}
    finally:
        if own:
            mirror.close()


# ------------------------------------------------------------------------------- set_setting
def _row_value(frame, label, value):
    """True when `value` reads on the same row as `label` (one OCR line, or a box whose
    vertical centre is within the label's height)."""
    if any(label_match(ln, f"*{norm(label)}*{norm(value)}*") for ln in frame.lines):
        return True
    a, b = frame.find(label), frame.find(value)
    if not a or not b:
        return False
    return abs((a[1] + a[3] / 2) - (b[1] + b[3] / 2)) <= max(a[3], b[3]) and b[0] > a[0]


def _known(pilot, label):
    frame, screen = pilot.look()
    if screen == UNKNOWN:
        pilot.stop(f"set-setting: this screen isn't in the catalog (looking for {label!r}); "
                   f"add it, then retry", Unknown)
    if not frame.has(label):
        pilot.stop(f"set-setting: {label!r} isn't on {screen}", Unknown)
    return frame, screen


@job("set-setting")
def set_setting(pilot, path=None, value=None, max_steps=20, progress=None):
    """Walk a '>'-separated menu path by OCR labels (each hop: highlight the label, confirm it
    on a catalogued screen whose confirm_ok allows it), then press Right on the last label until
    its row reads `value`, and back out to where it started. Stops as Unknown on screens that
    aren't catalogued (no settings screen is yet)."""
    parts = [p.strip() for p in str(path or "").split(">") if p.strip()]
    if not parts or value in (None, ""):
        return _refuse("set-setting needs --path 'A>B>Setting' and --value V", path=path)
    progress.update(path=path, value=value, walked=[])
    _, start = pilot.look()
    if start == UNKNOWN:
        pilot.stop("set-setting: the starting screen isn't in the catalog", Unknown)
    for label in parts[:-1]:
        _, screen = _known(pilot, label)
        spec = pilot.spec(screen)
        if spec.get("highlight") and (spec.get("options") or spec.get("nav")):
            pilot.highlight(label)
        pilot.confirm_on(screen, label)
        pilot._settle(screen, 30, 1.0)
        progress["walked"].append(label)
    final = parts[-1]
    frame, screen = _known(pilot, final)
    if pilot.spec(screen).get("highlight"):
        pilot.highlight(final)
        frame = pilot.frame
    presses = 0
    while not _row_value(frame, final, value):
        if presses >= max_steps:
            pilot.stop(f"{final} never read {value!r} after {presses} presses", Stuck)
        pilot.press("right")
        presses += 1
        frame, now = pilot.look()
        if now != screen:
            pilot.stop(f"changing {final} left {screen} for {now}", Stuck)
    progress.update(presses=presses)
    if start != screen:
        pilot.goto(start)
    return {"status": "ok", "path": path, "value": value, "presses": presses, "screen": screen,
            "back_on": pilot.screen}


# ------------------------------------------------------------------------------- verify_mods
def load_check(name):
    """tools/madden_pilot/checks/<name>.py; the name is a plain module name."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name or ""):
        raise ValueError(f"bad check name {name!r}")
    mod = importlib.import_module(f"tools.madden_pilot.checks.{name}")
    if not callable(getattr(mod, "run", None)):
        raise ValueError(f"check {name} has no run(pilot)")
    return mod


@job("verify-mods")
def verify_mods(pilot, check=None, progress=None):
    """Run checks/<check>.py's run(pilot) -> {"status": pass|fail|unknown, ...}."""
    try:
        mod = load_check(check)
    except (ValueError, ImportError) as e:
        return _refuse(str(e), check=check)
    progress.update(check=check)
    out = dict(mod.run(pilot) or {})
    status = out.get("status") if out.get("status") in ("pass", "fail", "unknown") else "unknown"
    return {**out, "status": status, "check": check}


# ------------------------------------------------------------------------------- quit
def _boot_holds(pilot, screen, looks=BOOT_HOLD_LOOKS, poll=BOOT_HOLD_POLL):
    """The screen after `looks` looks: a boot screen has to hold, or it was a frame on the way past it.

    `_quit_now` decides the title route on one look, and a single frame is not enough evidence there:
    a saved look taken with a franchise loaded classifies TITLE_SCREEN for the seconds between a
    quit-game confirmation and the hub behind it (audit-11 LV2 finding 1, `EASPORTS / O MADDEN$27`
    four seconds after `EXIT TO MENU`), and the sim overlay's `Simulating … ADVANCING TO NEXT WEEK`
    drew over a hub the same way. Nothing is pressed here, so holding costs only the poll.
    """
    for _ in range(max(0, looks - 1)):
        pilot.sleep(poll)
        _, seen = pilot.look()
        if seen != screen:
            return seen
    return screen


def _quit_from_title(pilot, screen, allow_quit=False):
    """LV2's quit route off the title (JR's ruling, M-1413 §1, 2026-11-13).

    The title's one control is the PRESS ANY BUTTON prompt, so the route presses it through to
    the main menu and walks the catalogue's own way to CURRENT FRANCHISES (TITLE_SCREEN →
    MAIN_MENU → FRANCHISE_LANDING → FRANCHISE_LIST). A cold-boot splash or the MMC warning on the
    way is pressed through by `wait_menu`, exactly as `launch` does. Nothing is loaded on the
    title, so no franchise is quit (`quit: false`): what the route buys is the screen the next
    load starts from. A desktop close is still not reachable by a key — EXIT MADDEN's
    `YES - EXIT TO DESKTOP` is never chosen — so this does not pretend to close Madden.

    `wait_menu` also accepts a loaded hub as a menu, and on a frame that merely *looked* like the
    title a hub means a franchise is behind it after all: the route then quits that one instead of
    reporting `quit: false` while `goto` quietly does it (audit-11 LV2 finding 1)."""
    _, seen = wait_menu(pilot, TITLE_QUIT_TIMEOUT)
    if seen in HUBS:
        loaded = pilot.loaded_franchise
        pilot.goto("FRANCHISE_LIST", allow_quit=allow_quit)
        return {"screen": "FRANCHISE_LIST", "quit": True, "franchise": loaded,
                "quit_route": "title", "start_screen": screen,
                "why": (f"Madden was on {screen} and the prompt led to a hub, so a franchise was "
                        "loaded after all; it was quit with the catalogued route to CURRENT "
                        "FRANCHISES (<save>-AUTOSAVE is written). Madden is still running (EXIT "
                        "MADDEN's YES - EXIT TO DESKTOP is never chosen)")}
    pilot.goto("FRANCHISE_LIST", allow_quit=allow_quit)
    return {"screen": pilot.screen, "quit": False, "loaded": False, "quit_route": "title",
            "start_screen": screen,
            "why": (f"Madden was on {screen} with nothing loaded: the title's PRESS ANY BUTTON "
                    "opened the main menu and the catalogued route was walked to CURRENT "
                    "FRANCHISES. No franchise was quit and Madden is still running (EXIT "
                    "MADDEN's YES - EXIT TO DESKTOP is never chosen)")}


def _quit_now(pilot, franchise=None, allow_quit=False):
    """The quit itself, without the job decorator: back out to FRANCHISE_LIST (Back > YES).

    From the title or the cold-boot splash nothing is loaded, so there is no franchise to quit;
    the job presses the title's own control and walks the catalogued route to CURRENT FRANCHISES
    (JR's ruling, M-1413 §1: LV2's quit route). Madden's one desktop exit is EXIT MADDEN's
    `YES - EXIT TO DESKTOP`, which the catalog refuses (only its NO is ever taken). Closing
    Madden is the driver's `kill`, which no job calls on purpose (MADDEN_PILOT.md: "Not done
    automatically: killing Madden"), so `quit` reports where it stands instead of pretending to
    reach the desktop.

    A boot screen must hold over `BOOT_HOLD_LOOKS` looks before the title route is taken
    (`_boot_holds`): a frame from a loaded franchise reads as the title for a moment, and taking
    that route from one pressed Space on a hub and then quit the franchise by accident, while the
    result said nothing had been quit (audit-11 LV2 finding 1). When the screen turns out to be a
    hub after all, the normal franchise route runs and `quit` is true."""
    tile_verified = False
    if franchise:
        # P8-12 F3: quitting writes <save>-AUTOSAVE, so the wrong franchise here is the most
        # expensive wrong one. The tile the pilot confirmed loading is the read it already has.
        tile_verified = bool(_verify_loaded_tile(pilot, franchise, doing="quit"))
        pilot.loaded_franchise = norm(tile_name(franchise))
    _, screen = pilot.look()
    if screen == "FRANCHISE_LIST":
        res = {"screen": screen, "quit": False, "why": "already on the franchise list"}
    elif screen in BOOT_SCREENS:
        screen = _boot_holds(pilot, screen)
        if screen in BOOT_SCREENS:
            res = _quit_from_title(pilot, screen, allow_quit=allow_quit)
        else:
            loaded = pilot.loaded_franchise
            pilot.goto("FRANCHISE_LIST", allow_quit=allow_quit)
            res = {"screen": "FRANCHISE_LIST", "quit": True, "franchise": loaded}
    else:
        # not the title after all: a load frame on the way to the hub. Fall through.
        loaded = pilot.loaded_franchise
        pilot.goto("FRANCHISE_LIST", allow_quit=allow_quit)
        res = {"screen": "FRANCHISE_LIST", "quit": True, "franchise": loaded}
    if franchise:
        res["franchise_verified"] = tile_verified
    return res


@job("quit")
def quit_franchise(pilot, franchise=None, allow_quit=False, progress=None):
    """Back out of the loaded franchise to the franchise list (Back > YES). The hub never shows
    the save name, so a fresh pilot doesn't know what is loaded: pass franchise="TUNE-x" when you
    know, or allow_quit=True after JR says yes (quitting writes <save>-AUTOSAVE).

    On the title or boot splash (held over several looks, so a load frame is not mistaken for it)
    nothing is loaded: the job presses the title's PRESS ANY BUTTON and walks the catalogued route
    to CURRENT FRANCHISES, reporting `quit: false` — or `quit: true` when the route turns out to
    lead to a loaded franchise (LV2). It cannot close Madden to the desktop — see `_quit_now`."""
    return {"status": "ok", **_quit_now(pilot, franchise=franchise, allow_quit=allow_quit)}


# ------------------------------------------------------------------------ draft class
# The measured route (docs/reference/DRAFT_CLASS_IMPORT_FLOW.md, read off JR's `load_draft.mov`,
# 2026-12-14): the Week-1 hub's draft-class card > DRAFT_CLASS_MENU > DRAFT_CLASS_FILES >
# DRAFT_CLASS_PROGRESS > the draft board the game opens itself > the scouting board > the hub.
# Every key it needs is Space or Back (the pilot's `select`/`back`); the footer's A/B/X are
# controller glyphs, not keys.
DRAFT_CLASS_ROUTE = ("HUB_WEEKLY", "DRAFT_CLASS_MENU", "DRAFT_CLASS_FILES", "DRAFT_CLASS_PROGRESS",
                     "DRAFT_BOARD", "SCOUTING_BOARD", "HUB_WEEKLY")
# The gate card's own body line. It is drawn only on the focused card, and it read whole where the
# headline did not (`ICHR OKIES / ILL WE SEE IN`, 2026-11-10), so it is the read that both proves
# the gate is unresolved and proves the draft-class card is the one a Space will act on.
DRAFT_CLASS_CARD_BODY = "CHOOSE THE TYPE OF DRAFT CLASS"
DRAFT_CLASS_CARD_HEADLINE = "APRIL S DRAFT"
DRAFT_CLASS_MENU_ROW = "IMPORT LOCAL FILE"
# What the file list shows for `CAREERDRAFT-DRAFTCLASS`: the list drops the CAREERDRAFT- prefix,
# so no year is ever on screen (JR's D9/D10).
DRAFT_CLASS_STAGED_ROW = "DRAFTCLASS"
# The first-time franchise's tutorial callout, which Space dismisses (JR, 2026-12-14).
DRAFT_CLASS_TUTORIAL = ("REVEAL THROUGH SCOUTING", "HIGH ENOUGH SCOUTED")
DRAFT_CLASS_SCREEN_TIMEOUT = 45          # a menu/list/board after one Space or Back
DRAFT_CLASS_IMPORT_TIMEOUT = 900         # the import banner itself (450 players in the recording)
DRAFT_CLASS_ROW_DATE = re.compile(r"\b\d{1,2}/\d{1,2}/\d{4}\b")


def _draft_class_card(pilot):
    """Whether the Week-1 draft-class card is on the hub frame the pilot is standing on.

    `HUB_WEEKLY_DRAFT_CARD` is the catalog's own name for the hub with that card selected. On the
    plain hub the read is the card's body line (and, when OCR read it whole, the headline): the
    body is drawn only on the focused card, so it is also the proof that Space will act on this
    card rather than on `BEARS WEEK` beside it.
    """
    if pilot.screen == "HUB_WEEKLY_DRAFT_CARD":
        return True
    frame = pilot.frame
    return bool(frame is not None and (frame.has(DRAFT_CLASS_CARD_BODY)
                                       or frame.has(DRAFT_CLASS_CARD_HEADLINE)))


def _class_file_rows(frame):
    """The file table's rows, one per DATE cell (M/D/YYYY), as their OCR lines.

    A row is read by its date because every row carries one and no header does, whether Windows
    OCR keeps the columns apart or joins a row into one line. A table whose dates do not read at
    all gives no rows, which the job treats as unreadable rather than as `NO FILES`.
    """
    return [line for line in (frame.lines if frame is not None else [])
            if DRAFT_CLASS_ROW_DATE.search(line)]


def _importing_players(frame):
    """The banner's `Importing N players` count, or None when the frame did not read it."""
    if frame is None:
        return None
    found = re.search(r"IMPORTING\s+(\d+)\s+PLAYERS?", frame.text.upper())
    return int(found.group(1)) if found else None


@job("draft-class")
def select_draft_class(pilot, season, save_dir=None, dry_run=False, stage_fn=None, progress=None):
    """Stage the season's class and import it through Madden's own Week-1 import (plan U2).

    The route is the one measured from `load_draft.mov` and catalogued in
    `docs/reference/DRAFT_CLASS_IMPORT_FLOW.md`; every safety rule below is a read the recording
    made possible:

    * the class is staged first (`draft_class_store.stage`, the fixed `CAREERDRAFT-DRAFTCLASS`),
      because the game reads the saves folder when the list opens;
    * the hub's draft-class card is acted on only after its own body line reads, and the card's
      absence is reported as `already_imported` with no key pressed — after an import the card is
      gone from the Week-1 row;
    * on the menu two Downs go to `IMPORT LOCAL FILE` and Space is confirmed there only (the
      border read must show it selected too); `KEEP AUTO GENERATED ROOKIES` is never confirmed;
    * on the file list the job requires exactly one row that reads `DRAFTCLASS`; `NO FILES`, two
      rows, or another file name stop the run with nothing pressed, because the pilot never
      guesses which class to import;
    * nothing is pressed through the import banner — the game opens the draft board itself;
    * the tutorial callout is dismissed with Space only when its own words read, then Back is spent
      once to the scouting board and once more to the hub, each landing checked by its screen. A
      Back on the hub opens the quit dialog, so no Back is ever sent from there.

    `--dry-run` (or `dry_run=True`) stages nothing, presses nothing and returns the route it would
    take. `stage_fn` is the test seam for `draft_class_store.stage`.
    """
    season = int(season)
    saves = save_dir or os.environ.get(draft_class_store.ENV_SAVES_DIR) or DEFAULT_SAVES_DIR
    stage_fn = stage_fn or draft_class_store.stage
    try:
        staged = stage_fn(season, saves, dry_run=dry_run)
    except SystemExit as exc:
        return _refuse(str(exc), season=season)
    if progress is not None:
        progress.update(staged=staged)
    if dry_run:
        print(f"[dry-run] draft-class: would stage {staged['source']} as {staged['target']} "
              f"({staged['bytes']} bytes), press no key, and walk "
              + " > ".join(DRAFT_CLASS_ROUTE), flush=True)
        return {"status": "ok", "season": season, "staged": staged, "entries": None,
                "selected": None, "players": None, "route": list(DRAFT_CLASS_ROUTE),
                "dry_run": True}

    frame, screen = pilot.look()
    if screen not in HUBS:
        pilot.stop(f"draft-class runs from a loaded franchise's hub, and the frame reads {screen}: "
                   f"load the franchise (and its Week-1 hub) and run it again", Stuck)
    if screen not in ("HUB_WEEKLY", "HUB_WEEKLY_DRAFT_CARD"):
        pilot.goto("HUB_WEEKLY")
        frame, screen = pilot.look()
    route = [pilot.screen]
    if not _draft_class_card(pilot):
        return {"status": "already_imported", "season": season, "staged": staged, "route": route,
                "why": (f"the {pilot.screen} row carries no draft-class card: the season's class is "
                        f"already settled, so nothing was imported and no key was pressed (the "
                        f"staged copy is left in the saves folder for the next attempt)")}

    # The card's measured action is controller X, the pilot's Space. HUB_WEEKLY forbids Space
    # (its other cards open their own screens), so this one press is made directly and only after
    # the card's own body line proved the draft-class card is the focused one — the same bounded
    # direct press `wait_menu` makes on a boot frame that has no labelled button.
    pilot.press("select", _confirm=True, wait=1.0)
    frame, screen = pilot.wait_for("DRAFT_CLASS_MENU", timeout=DRAFT_CLASS_SCREEN_TIMEOUT)
    route.append(screen)
    for _ in range(2):                  # the measured route: two Downs, which clamp on the last row
        pilot.press("down")
        frame, screen = pilot.look()
        if screen != "DRAFT_CLASS_MENU":
            pilot.stop(f"a Down on DRAFT_CLASS_MENU left it for {screen}: the menu moved under "
                       f"the walk, so IMPORT LOCAL FILE is not confirmed", Stuck)
    pilot.confirm_on("DRAFT_CLASS_MENU", DRAFT_CLASS_MENU_ROW)

    frame, screen = pilot.wait_for("DRAFT_CLASS_FILES", timeout=DRAFT_CLASS_SCREEN_TIMEOUT)
    route.append(screen)
    if frame.has("NO FILES"):
        pilot.stop(f"the draft-class file list reads NO FILES: {staged['target']} was staged, but "
                   f"Madden lists no class file, so nothing was imported and no key was pressed "
                   f"(check the saves folder the game reads)", Stuck)
    rows = _class_file_rows(frame)
    if len(rows) != 1:
        read = " / ".join(line for line in frame.lines if line)[:400]
        pilot.stop(f"the draft-class file list holds {len(rows)} file row(s), not the one staging "
                   f"leaves: {read!r}. Another class file is in the saves folder, and the pilot "
                   f"never guesses which one to import, so no key was pressed", Stuck)
    if not frame.has(DRAFT_CLASS_STAGED_ROW):
        read = " / ".join(line for line in frame.lines if line)[:400]
        pilot.stop(f"the draft-class file list's one row does not read {DRAFT_CLASS_STAGED_ROW} "
                   f"({read!r}): the staged name is CAREERDRAFT-DRAFTCLASS and another name is "
                   f"not confirmed", Stuck)
    entries = len(rows)
    pilot.confirm_on("DRAFT_CLASS_FILES", DRAFT_CLASS_STAGED_ROW)

    # The import banner draws itself and reports a percentage that overwrites the frame; the game
    # opens the draft board when it finishes. Nothing is pressed here (there is no overwrite
    # confirmation in the measured flow), and the board may arrive without the banner being
    # caught on a look.
    frame, screen = pilot.wait_for(("DRAFT_CLASS_PROGRESS", "DRAFT_BOARD"),
                                   timeout=DRAFT_CLASS_SCREEN_TIMEOUT)
    players = None
    if screen == "DRAFT_CLASS_PROGRESS":
        route.append(screen)
        players = _importing_players(frame)
        frame, screen = pilot.wait_for("DRAFT_BOARD", timeout=DRAFT_CLASS_IMPORT_TIMEOUT)
    route.append(screen)

    if any(frame.has(word) for word in DRAFT_CLASS_TUTORIAL):
        # A first-time franchise draws `Reveal Through Scouting` over the board; Space dismisses it
        # (JR, 2026-12-14). It is dismissed only when its own words read, and the board must still
        # be there afterwards.
        pilot.dismiss("DRAFT_BOARD")
        frame, screen = pilot.look()
        if screen != "DRAFT_BOARD":
            pilot.stop(f"dismissing the draft board's tutorial callout left {screen}, not the "
                       f"board: handing back rather than pressing on", Stuck)
    if pilot.screen != "DRAFT_BOARD":
        pilot.stop(f"the import ended on {pilot.screen}, not the draft board the game opens "
                   f"itself: no Back is spent from an unread screen", Stuck)

    # Back to the scouting board, then Back to the hub — each hop checked by its own screen, so a
    # Back is never repeated blind and never sent from the hub (Back there opens the quit dialog).
    pilot.press("back")
    frame, screen = pilot.wait_for("SCOUTING_BOARD", timeout=DRAFT_CLASS_SCREEN_TIMEOUT)
    route.append(screen)
    pilot.press("back")
    frame, screen = pilot.wait_for("HUB_WEEKLY", timeout=DRAFT_CLASS_SCREEN_TIMEOUT)
    route.append(screen)
    return {"status": "ok", "season": season, "staged": staged, "entries": entries,
            "selected": DRAFT_CLASS_STAGED_ROW, "players": players, "route": route,
            "card_after": _draft_class_card(pilot)}


JOBS = {"launch": launch, "clone-save": clone_save, "sim-season": sim_season, "advance": advance,
        "watch-game": watch_game, "boot-game": boot_game, "restore-saves": restore_saves_job,
        "catch-up": catch_up, "set-setting": set_setting,
        "verify-mods": verify_mods, "quit": quit_franchise,
        "draft-class": select_draft_class}
