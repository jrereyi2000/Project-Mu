"""Madden pilot CLI (docs/done/MADDEN_PILOT_AND_TUNING_PLAN.md section 2.3).

    python3 -m tools.madden_pilot launch      [--pack "Mu Base"] [--direct-exe PATH]
    python3 -m tools.madden_pilot clone-save  [--from CAREER-MU2026] --to CAREER-TUNE-<name>
    python3 -m tools.madden_pilot sim-season  --save CAREER-TUNE-<name> [--managed] [--to "week N"|regular-season-end|playoffs-end]
                                              [--allow-changed-save]
    python3 -m tools.madden_pilot advance     --save CAREER-TUNE-<name> [--no-quit] [--allow-changed-save]
    python3 -m tools.madden_pilot watch-game  --save CAREER-TUNE-<name> [--to kickoff|halftime] [--hold-seconds N] [--allow-changed-save]
    python3 -m tools.madden_pilot boot-game   --save CAREER-TUNE-<name> [--to pregame|kickoff] [--pack P] [--park-saves] [--direct-exe PATH] [--allow-changed-save]
    python3 -m tools.madden_pilot restore-saves [--manifest PATH]
    python3 -m tools.madden_pilot catch-up    --save CAREER-<name> [--to-week N] [--dsn ...]
    python3 -m tools.madden_pilot set-setting --path "Settings>Gameplay>Accel Clamp" --value Off
    python3 -m tools.madden_pilot verify-mods --check first_down_line
    python3 -m tools.madden_pilot quit        [--franchise TUNE-<name>] [--allow-quit]
  a stepped run (PILOT_STEP_ADVANCE_PLAN; sim-season, advance and watch-game, one bounded step
  per call on a run dir that outlives the process):
    python3 -m tools.madden_pilot step-start  --mode watch-game|sim-season|advance --save CAREER-TUNE-<name>
                                              [--to T] [--pack P] [--franchise F] [--managed]
                                              [--hold-seconds N] [--ready-token T] [--boundary action|clock|play]
    python3 -m tools.madden_pilot step-do     --run-dir DIR --action look|wait|key|confirm|dismiss|goto|sim-chunk|write-ready|finish ...
    python3 -m tools.madden_pilot step-status --run-dir DIR
  `--allow-changed-save` (every job and step verb that names a CAREER-TUNE-* clone) runs against a
  clone whose sha256 changed since the last recorded run, and the receipt says it was used; without
  it that clone is refused, both hashes named (MADDEN_PILOT.md §5.9).
  the three stepped jobs take no flag = one step and a hand-back (exit 2, handback.json);
  `--step` spells that default out, `--resume DIR` continues a stepped run in DIR (one step, then
  a hand-back), `--auto` runs the whole measured route in one process (batch callers; a
  non-safety stop still hands back with exit 2), and `--boundary action|clock|play` records the
  step granularity in the session. `--step` and `--auto` are mutually exclusive, `--auto` refuses
  `--resume` (a scripted route cannot continue a stepped session) and `--auto` refuses a
  `--run-dir` that already holds a session's `steps/`: every run gets a fresh run dir.
  a guarded spike (MADDEN_SPIKE_AGENT_PLAN):
    python3 -m tools.madden_pilot spike-start --brief BRIEF.json
    python3 -m tools.madden_pilot spike-look|spike-key|spike-confirm|spike-goto|spike-record|
        spike-check|spike-end|spike-analyze --brief BRIEF.json ...
  common: [--run-dir DIR] [--dry-run]

Every run writes data/pilot_runs/<YYYY-MM-DD_HHMMSS>_<job>/ (steps/NNNN_<screen>.png/.json,
result.json, stop.json on a stop) and prints result.json. Exit code 0 for ok/pass, 2 for
unknown, 1 otherwise.

--dry-run swaps the Windows driver for ScriptedMadden: a fake Madden built from catalog.json
that walks the planned route and prints every look and key. It touches no PC: nothing is
launched, copied, pressed or sent to ntfy.
"""
import argparse
import datetime
import json
import sys
import time
from pathlib import Path

from tools.madden_pilot import jobs, navigate, spike, step_advance, vision, win
from tools.madden_pilot.navigate import ROOT, TITLE, Pilot
from tools.madden_pilot.screens import UNKNOWN, Frame, classify, load_catalog, norm

LOADING = "LOADING"            # a frame with no catalogued words (classifies as UNKNOWN)
POSTSEASON = "POSTSEASON"      # stands in for the post-season screens, which aren't catalogued yet
REGULAR_WEEKS = 18
# The in-game screens (watch-game, VISUAL_MOD_CHECK_PLAN 2.5): the fake Madden shows a scorebug
# on them and sims the clock the way the supersim controls do.
GAME_SCREENS = ("GAME_KICKOFF", "GAME_KICKOFF_RECEIVE", "GAME_PLAY", "GAME_PLAY_CALL",
                "PAUSE_MENU", "SUPERSIM_MENU", "SUPERSIM_JUMP_FORWARD")
FAKE_SIM_STEP_SECONDS = 25     # a JUMP TO NEXT PLAY press. Madden moves ~4 s (S-1); the fake
                              # moves a quarter in a couple of dozen presses so a dry run is short
FAKE_POSSESSION_SECONDS = 120  # CHANGE OF POSSESSION: one drive, about two minutes (S-1)
FAKE_SNAP_SECONDS = 6          # a snap burns a few seconds of clock
QUARTER_WORDS = {1: "1st", 2: "2ND", 3: "3RD", 4: "4TH"}   # mixed case, like the scorebug's OCR


class ScriptedMadden:
    """A fake Madden for --dry-run and tests. Screens and moves come from catalog.json: each
    screen shows its `all` words, its first `any` word and its options; each exit's last step
    (a key, or a confirm on a label) leads to its target. On top of that it scripts what the
    catalog can't say: confirming a franchise tile opens PROGRESSION_WARNING, Proceed loads the
    Weekly Hub, NEXT WEEK sims (a few loading frames), adds a week and shows COACH_PROGRESS for
    three Space presses, and Tab (savepoint) shows a loading frame. After week 18 the header
    reads WILD CARD, and NEXT WEEK from there opens an uncatalogued screen (UNKNOWN), as the
    real post-season will until its screens are catalogued.

    A season game is scripted too (spike S-1's route): PLAY SEASON GAME > the pregame pivot >
    READY > a loading intro > GAME_KICKOFF > the kick (a Space hold) > GAME_PLAY, with Escape to
    the pause menu, SUPER SIM to the supersim screen, JUMP FORWARD to its three choices, and a
    scorebug clock that NEXT QUARTER, CHANGE OF POSSESSION and JUMP TO NEXT PLAY move.
    """

    def __init__(self, catalog, start="FRANCHISE_LIST", tiles=("TUNE-SPIKE",), year=2026, week=1,
                 intro=0, out=print):
        self.catalog = catalog
        self.screens = catalog["screens"]
        self.keymap = catalog.get("keys", {})
        self.tiles = list(tiles)
        self.year, self.week = year, week
        self.out = out
        self.t = 0.0
        self.keys = []
        self.key_log = []
        self.looks = 0
        self.game_quarter = 1
        self.game_seconds = 660       # "1st 11:00": the kickoff scorebug spike S-1 read
        self.pending = [LOADING] * intro      # frames shown before the current screen
        self.progress_tabs = 0
        self.moves = {}
        for name, spec in self.screens.items():
            for target, steps in (spec.get("exits") or {}).items():
                op, arg = steps[-1][0], steps[-1][1]
                # `setdefault`: one screen can carry two exits with the same last step (HUB_GAMEDAY's
                # `tab_prev` reaches OPTIONS in a clean week and the LIVE EVENT tab in an event week),
                # and the fake must take the same first edge the planner takes rather than let the
                # last one win (M-3270 LOW-2).
                if op == "confirm":
                    self.moves.setdefault((name, "space", norm(arg)), target)
                    if not spec.get("options"):     # a lone Space screen: BOOT_SPLASH, TITLE_SCREEN
                        self.moves.setdefault((name, "space", None), target)
                elif op != "highlight":
                    # 'dismiss' (ACCOUNT_ERROR, EXIT_MADDEN) is Space on the focused button, so it
                    # fires whatever the highlight reads; other keys land on the screen as a whole
                    key = "space" if op == "dismiss" else self.keymap.get(op, op)
                    labels = [None, *(spec.get("options") or [])] if op == "dismiss" else [None]
                    for lab in labels:
                        self.moves.setdefault((name, key, norm(lab) if lab else None), target)
        self.screen, self.idx = None, 0
        self.go(start)

    # ------------------------------------------------------------ state
    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += max(float(s), 0.01)

    def go(self, screen):
        self.screen = screen
        opts = self.options
        default = self.screens.get(screen, {}).get("default")
        self.idx = opts.index(default) if default in opts else 0

    @property
    def options(self):
        if self.screen == "FRANCHISE_LIST":
            return self.tiles
        opts = list(self.screens.get(self.screen, {}).get("options") or [])
        if self.screen == "HUB_GAMEDAY" and self.week <= 1:
            opts = [o for o in opts if o != "WEEKLY RECAP"]     # no recap tile before a played week
        return opts

    @property
    def highlight(self):
        return self.options[self.idx] if self.options else None

    @property
    def game_clock(self):
        """The scorebug's game clock, in the shape the pilot reads ("1st 11:00", "2ND 0:18")."""
        return f"{QUARTER_WORDS[self.game_quarter]} {self.game_seconds // 60}:{self.game_seconds % 60:02d}"

    def header(self):
        if self.week > REGULAR_WEEKS:
            return f"{self.year}. WILD CARD"
        return f"{self.year}. WEEK {self.week}"

    def lines(self, screen):
        if screen not in self.screens:
            base = [] if screen == LOADING else \
                ["PLAYOFF PICTURE", "WILD CARD ROUND"] if screen == POSTSEASON else [screen]
        else:
            spec = self.screens[screen]
            words = list(spec.get("all", [])) + list(spec.get("any", [])[:1])
            if screen == "FRANCHISE_LIST":
                # The real list's chrome, on every captured frame: its title, the create button and
                # the ACCEPT DELETE BACK footer. Leaving the footer out is what hid the F1 bug (the
                # fake could never make `BACK` look like a stray tile), so it is drawn here.
                base = words + self.tiles + ["CREATE NEW LEAGUE", jobs.LIST_FOOTER]
            elif self.options:
                # Lay the option rows out first, where the screen really draws them: a menu's
                # `all` word is often also one of its options (PAUSE_MENU's RESUME), and the
                # pilot reads a highlight's direction from the option boxes' own row.
                base = list(self.options) + [w for w in words if w not in self.options]
            else:
                base = words
            if screen in ("HUB_WEEKLY", "QUIT_CONFIRM"):
                base.append(self.header())
        if screen in GAME_SCREENS:
            base = base + [self.game_clock, ":40"]      # the play clock is not the game clock
        out = []
        for ln in base:
            if ln not in out:
                out.append(ln)
        return out

    def words(self, lines):
        # CURRENT FRANCHISES lays its tiles out along one row, so their x positions order the
        # list; every other screen is a column (the pilot's highlight logic compares x).
        if self.screen == "FRANCHISE_LIST":
            row = [w for ln in lines if ln in self.tiles for w in ln.split()]
            # The real list draws its `ACCEPT DELETE BACK` footer along the frame's bottom strip
            # (a captured 1080p frame has it at y=1043 of 1080, 96.6%), not up among the tiles.
            # Keep it there: the spike agent's hard-stop scan skips only that bottom band, so a
            # mid-frame footer would name `DELETE` and stop a spike standing on the list.
            return [{"text": w, "box": [100 + 200 * (row.index(w) if w in row else 0), 600, 150, 30],
                     "line": len(row)} for w in row] + \
                   [{"text": w, "box": [100 + 120 * j, 1390 if ln == jobs.LIST_FOOTER else 40 * i, 100, 30],
                     "line": i}
                    for i, ln in enumerate(lines) if ln not in self.tiles
                    for j, w in enumerate(ln.split())]
        return [{"text": w, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i}
                for i, ln in enumerate(lines) for j, w in enumerate(ln.split())]

    def check(self):
        """Screens whose generated words don't classify back to themselves (should be none)."""
        bad = []
        current = self.screen
        try:
            for name in self.screens:
                if not self.screens[name].get("all") and not self.screens[name].get("any"):
                    continue
                # Build the frame as that screen, not as whatever the fake is standing on: the
                # franchise-list tile layout is per-screen and would otherwise leak into every
                # other screen's OCR (a `line_is` check would then never see a whole line).
                self.screen = name
                got = classify(Frame(None, self.words(self.lines(name))), self.catalog)
                if got != name:
                    bad.append((name, got))
        finally:
            self.screen = current
        return bad

    # ------------------------------------------------------------ driver
    def call(self, cmd):
        op = cmd[0]
        if op == "windows":
            return {"ok": True, "windows": [{"title": TITLE, "pid": 1, "minimized": False, "exe": "Madden27.exe"}]}
        if op == "focus":
            return {"ok": True, "hwnd": 1}
        if op == "look":
            self.looks += 1
            show = self.pending.pop(0) if self.pending else self.screen
            lines = self.lines(show)
            extra = f"  ({self.header()})" if self.header() in lines else ""
            self.out(f"  look  -> {show if show in self.screens else UNKNOWN + ' (' + show.lower() + ')'}{extra}")
            return {"ok": True, "png": None, "size": [2560, 1440], "words": self.words(lines)}
        if op == "key":
            name = cmd[cmd.index("--name") + 1]
            times = int(cmd[cmd.index("--times") + 1]) if "--times" in cmd else 1
            hold = float(cmd[cmd.index("--hold") + 1]) if "--hold" in cmd else None
            self.key_log.append({"name": name, "screen": self.screen, "hold": hold, "times": times})
            for _ in range(times):
                before, hl = self.screen, self.highlight
                self.keys.append(name)
                self.on_key(name)
                on = f" on {hl}" if hl and name == self.keymap.get("select", "space") else ""
                self.out(f"  key   {name:<9} {before}{on} -> {self.screen}")
            return {"ok": True, "name": name, "sent": times}
        if op == "record":
            out_dir = Path(cmd[cmd.index("--dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            from PIL import Image
            for index in range(3):          # three blank frames stand in for the burst
                Image.new("RGB", (64, 36), (18, 18, 24)).save(out_dir / f"frame_{index:04d}.jpg", "JPEG")
            self.out(f"  record -> 3 blank frames in {out_dir.name} (dry run)")
            return {"ok": True, "dir": str(out_dir), "frames": 3, "fps_actual": 5.0,
                    "size": [2560, 1440]}
        if op in ("run", "kill"):
            self.out(f"  {op}  {' '.join(map(str, cmd[1:]))} (dry run: not done)")
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {op}"}

    def on_key(self, name):
        spec = self.screens.get(self.screen, {})
        select = self.keymap.get("select", "space")
        if self.screen == "COACH_PROGRESS" and name == select:
            self.progress_tabs -= 1
            if self.progress_tabs <= 0:
                self.go("HUB_WEEKLY")
            return
        fwd, back = ("down", "up") if spec.get("nav", "vertical") == "vertical" else ("right", "left")
        if name in (fwd, back) and self.options:
            self.idx = max(0, min(len(self.options) - 1, self.idx + (1 if name == fwd else -1)))
            return
        label = self.highlight
        if name == "esc" and self.screen == "GAME_PLAY":
            self.go("PAUSE_MENU")
            return
        if name == "backspace" and self.screen == "SUPERSIM_MENU":
            # measured 2026-11-12: Back returns to the offensive play call, not the pause menu (F10)
            self.go("GAME_PLAY_CALL")
            return
        if self.game_key(name, label, select):
            return
        if name == select:
            if spec.get("loads_franchise") and label:
                self.pending = [LOADING]
                self.go("PROGRESSION_WARNING")
                return
            if self.screen == "PROGRESSION_WARNING" and label == "PROCEED WITHOUT PROGRESSION":
                self.pending = [LOADING] * 3
                self.go("HUB_WEEKLY")
                return
            if self.screen == "ADVANCE_MENU" and label in ("NEXT WEEK", "FORCE ADVANCE") and self.week > REGULAR_WEEKS:
                self.go(POSTSEASON)
                return
            if self.screen == "ADVANCE_MENU" and label in ("NEXT WEEK", "FORCE ADVANCE"):
                self.pending = [LOADING] * 3
                self.week += 1
                self.progress_tabs = 3
                self.go("COACH_PROGRESS")
                return
        if name == self.keymap.get("savepoint"):
            self.pending = [LOADING]
            return
        target = self.moves.get((self.screen, name, norm(label) if name == select and label else None))
        if target:
            self.go(target)

    def game_key(self, name, label, select):
        """The in-game route the catalog can't script: the game-start chain and the sim controls.

        Scripted rather than an exit because the pivot's only control has no OCR label and the
        intro between READY and kickoff is unattended, and because the sim controls move the fake
        clock rather than a screen. True when it handled the key.
        """
        if name != select:
            return False
        if self.screen == "HUB_GAMEDAY" and label == "PLAY SEASON GAME":
            self.pending = [LOADING]
            self.go("GAME_PREGAME_PIVOT")
        elif self.screen == "GAME_PREGAME_PIVOT":
            self.pending = [LOADING]
            self.go("GAME_PREGAME_READY")
        elif self.screen == "GAME_PREGAME_READY" and label == "READY":
            self.pending = [LOADING] * 3          # the ~40 s broadcast intro, no press needed
            self.go("GAME_KICKOFF")
        elif self.screen == "GAME_KICKOFF":
            self.go("GAME_PLAY")
        elif self.screen == "PAUSE_MENU" and label == "SUPER":
            self.pending = [LOADING]
            self.go("SUPERSIM_MENU")
        elif self.screen == "PAUSE_MENU" and label == "RESUME":
            self.go("GAME_PLAY")
        elif self.screen == "PAUSE_MENU" and label == "QUIT GAME":
            self.pending = [LOADING]
            self.go("QUIT_GAME_CONFIRM")
        elif self.screen == "QUIT_GAME_CONFIRM" and label == "YES - EXIT TO MENU":
            self.pending = [LOADING]
            self.go("FRANCHISE_LIST")
        elif self.screen == "SUPERSIM_MENU" and label == "JUMP FORWARD":
            self.go("SUPERSIM_JUMP_FORWARD")
        elif self.screen == "SUPERSIM_MENU" and label == "JUMP TO NEXT PLAY":
            self.pending = [LOADING]
            self.game_seconds = max(0, self.game_seconds - FAKE_SIM_STEP_SECONDS)
            self.go("SUPERSIM_MENU")      # the sim screen comes back with the top item selected
        elif self.screen == "SUPERSIM_JUMP_FORWARD" and label == "NEXT QUARTER":
            self.pending = [LOADING]
            self.game_quarter = min(4, self.game_quarter + 1)
            self.game_seconds = 900
            self.go("SUPERSIM_MENU")
        elif self.screen == "SUPERSIM_JUMP_FORWARD" and label == "CHANGE OF POSSESSION":
            self.pending = [LOADING]
            self.game_seconds = max(0, self.game_seconds - FAKE_POSSESSION_SECONDS)
            self.go("SUPERSIM_MENU")
        elif self.screen in ("GAME_PLAY", "GAME_PLAY_CALL"):
            self.game_seconds = max(0, self.game_seconds - FAKE_SNAP_SECONDS)
        else:
            return False
        return True


class DryMirrorStore:
    """Stand-in for nfl_mirror_settings/nfl_mirror_weeks in --dry-run: the mirror is on and every
    week the job asks about reads WRITTEN, so the fake loop never waits."""

    def __init__(self, season=jobs.CATCH_UP_SEASON):
        self.season = season

    def settings(self):
        return {"enabled": True, "season": self.season, "last_week": None}

    def week_status(self, season, week):
        return "WRITTEN"

    def close(self):
        pass


ROUTES = {
    "sim-season": ("FRANCHISE_LIST > highlight {tile} > Space > PROGRESSION_WARNING (Proceed) > HUB_WEEKLY "
                   "(read 2026. WEEK N) > [Z > HUB_GAMEDAY > highlight ADVANCE WEEK > Space > ADVANCE_MENU > "
                   "FORCE ADVANCE > sim > COACH_PROGRESS x3 > HUB_WEEKLY (read week)] until {to} > Tab (savepoint) > "
                   "Backspace > QUIT_CONFIRM (YES) > FRANCHISE_LIST"),
    "advance": "FRANCHISE_LIST > highlight {tile} > Space > PROGRESSION_WARNING (Proceed) > hub > GAMEDAY > "
               "ADVANCE WEEK > FORCE ADVANCE > SIM AHEAD > (read the stop) > Backspace > QUIT_CONFIRM (YES) > "
               "FRANCHISE_LIST",
    "catch-up": "FRANCHISE_LIST > highlight {tile} > Space > PROGRESSION_WARNING (Proceed) > hub > GAMEDAY > "
                "ADVANCE WEEK > FORCE ADVANCE > sim > Backspace > QUIT_CONFIRM (YES) > main menu > wait for "
                "nfl_mirror_weeks WRITTEN > reload > ... until the first LIVE week (or --to-week)",
    "launch": "MMCModManager.exe -launch {pack} > wait for the Madden window > press through ACCOUNT ERROR, "
              "splash and title > a menu (MAIN_MENU, FRANCHISE_LANDING or FRANCHISE_LIST); "
              "--direct-exe PATH starts Madden27.exe itself after the applied pack is verified, with no "
              "EALauncher/RTP handoff (launch_route: direct-exe)",
    "quit": "hub > Backspace > QUIT_CONFIRM (YES, TUNE-* or --allow-quit only) > FRANCHISE_LIST",
    "set-setting": "walk {path} by OCR labels on catalogued screens > Right until the row reads {value} > back",
    "verify-mods": "run checks/{check}.py",
    "draft-class": "the loaded franchise's HUB_WEEKLY (Week 1, only when its row still carries the draft-class "
                   "card) > Space on the card (its body line is the read that proves the card is focused) > "
                   "DRAFT_CLASS_MENU (Down x2, Space on IMPORT LOCAL FILE) > DRAFT_CLASS_FILES (exactly one row "
                   "reading DRAFTCLASS, Space; NO FILES or a second row is a stop) > DRAFT_CLASS_PROGRESS "
                   "(Importing N players, no key) > DRAFT_BOARD (the game opens it; Space only if the "
                   "Reveal Through Scouting callout reads) > Backspace > SCOUTING_BOARD > Backspace > "
                   "HUB_WEEKLY (the card is gone)",
    "clone-save": "copy {src} to {dst} in MADDEN_SAVES_DIR",
    "watch-game": "FRANCHISE_LIST > highlight {tile} > Space > PROGRESSION_WARNING (Proceed) > hub > GAMEDAY > "
                  "highlight PLAY SEASON GAME > Space (this job's policy; the catalog still allows ADVANCE WEEK "
                  "only) > GAME_PREGAME_PIVOT > Space > GAME_PREGAME_READY (READY) > ~40 s intro > GAME_KICKOFF > "
                  "Space held 1.5 s (a receiving start shows GAME_KICKOFF_RECEIVE instead: no key, wait for the "
                  "CPU kick to reach GAME_PLAY_CALL) > ready.json > hold {hold_seconds}s pressing nothing "
                  "[halftime also: Esc > PAUSE_MENU > SUPER > SUPERSIM_MENU > JUMP FORWARD > NEXT QUARTER > "
                  "CHANGE OF POSSESSION x2 > JUMP TO NEXT PLAY until the clock reads 1-19 s in Q2 > Backspace > "
                  "GAME_PLAY_CALL (or PAUSE_MENU + RESUME) > re-read the Q2 clock > the half's last snap; supersim "
                  "stops on SUPERSIM_MENU] > leave: "
                  "PAUSE_MENU > highlight QUIT GAME (this job's policy; the catalog does not allow it) > Space > "
                  "QUIT_GAME_CONFIRM (EXIT GAME modal) > highlight YES - EXIT TO MENU > Space > "
                  "where it lands (FRANCHISE_LIST reported, not assumed)",
    "boot-game": "launch {pack} (MMCModManager.exe -launch, unless Madden runs) > window > cold boot (ACCOUNT "
                 "ERROR, BOOT_SPLASH, TITLE_SCREEN) > a menu > CURRENT FRANCHISES > highlight {tile} > Space > "
                 "PROGRESSION_WARNING (Proceed) > hub (must be a regular-season game week matching {save}) > "
                 "GAMEDAY > highlight PLAY SEASON GAME > Space (this job's policy) > GAME_PREGAME_PIVOT > Space > "
                 "GAME_PREGAME_READY [--to pregame stops here] [--to kickoff: READY > EA wipe > "
                 "first opening-graphics frame (or GAME_KICKOFF / GAME_KICKOFF_RECEIVE if skipped), "
                 "no key] > hand back to JR (no kick, no play); on a timeout "
                 "or an unrecognised screen: handback.json, no further key"
                 "[--park-saves: park every other save in Mu Saves Parked/<stamp>/ first, read the one tile "
                 "instead of searching, restore in a finally]"
                 "[--direct-exe PATH: the same boot on the direct route, launch_route: direct-exe]",
    "restore-saves": "move every save a parked boot moved back into the saves folder (newest unrestored park "
                     "under Mu Saves Parked/, or --manifest PATH); never deletes or overwrites",
}


def _step_flags(parser):
    """`--step` / `--auto` / `--resume` / `--boundary` on the three stepped jobs (plan §2.2-§2.3).

    With no flag a job runs **one** step and hands back (D3=A), so `--step` is the explicit
    spelling of the default; `--resume DIR` continues the stepped run in DIR; and `--auto` is the
    batch caller's bounded route in one process (which still hands back, exit 2, at a screen it
    will not press through).

    `--step` and `--auto` are one command's worth of choice, so they are mutually exclusive (JR,
    2026-11-13, M-1365): a usage error exits 1 through `_Parser.error`, never 2. `--auto`
    together with `--resume` is refused in `main()` for the same reason: the scripted route
    cannot continue a session that was stepped (M-1349 MED-2).
    """
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--step", action="store_true",
                      help="run one step and hand back (the default; --resume continues a run)")
    mode.add_argument("--auto", action="store_true",
                      help="run the whole measured route in one process (batch callers); a "
                           "non-safety stop still hands back with exit 2; not with --resume")
    parser.add_argument("--resume", metavar="DIR",
                        help="continue the stepped run already in DIR (one step, then a hand-back)")
    parser.add_argument("--boundary", default="action", choices=step_advance.BOUNDARIES,
                        help="the step granularity recorded in the session (action today)")


class _Parser(argparse.ArgumentParser):
    """A usage error exits 1, like every other refusal (M-1349 F9).

    Exit 2 is `_exit_code`'s hand-back code ("the run dir is waiting for you"); a mistyped flag
    is a caller error and must not read as one. The subparsers inherit this class.
    """

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def _direct_exe_flag(parser):
    """`--direct-exe` on the two launching jobs: opt in to the no-RTP direct start (M-1987).

    Off by default and never implied: the route skips the Mod Manager's own launch, so it is only
    useful for the offline-friendly experiment and every receipt says which route ran
    (`launch_route`). The value is the game's own exe (a Windows or WSL path); the job refuses
    before pressing any key when it is not there or when the requested pack is not applied.
    """
    parser.add_argument("--direct-exe", metavar="PATH",
                        help="start the game's own exe (Madden27.exe) after the pack is applied, "
                             "instead of MMCModManager -launch (no EALauncher/RTP hand-off; the "
                             "possible route round EA Desktop's offline-mode splash). Opt-in, and "
                             "the result records launch_route: direct-exe")


def _sha_guard_flag(parser):
    """`--allow-changed-save` on every job that names a CAREER-TUNE-* clone (JR 2026-11-19).

    Each of those jobs records the clone's sha256 on its receipt and refuses a clone that no
    longer hashes to what the last run left, naming both hashes (MADDEN_PILOT.md §5.9). This is
    the debug escape: it runs anyway and the receipt says it was used. The stepped routes
    (`step-start`/`step-do` and the three stepped jobs) take the same flag: every call re-reads
    the clone, so a resumed step is guarded exactly as a one-shot job is."""
    parser.add_argument("--allow-changed-save", action="store_true",
                        help="run even though the CAREER-TUNE-* clone's sha256 changed since the last "
                             "recorded run; the receipt records that the escape was used")


def _splash_flag(parser):
    """`--keep-splash` on the two jobs that start the game (JR 2026-11-19).

    The launch path kills the EA splash holders (`EALaunchHelper.exe`, `EALauncher.exe` and
    `EADesktop.exe`) as soon as `Madden27.exe` exists, and clears a stale one before the start,
    because the helper's shared-RTP splash otherwise sits over the game for the whole session
    (`MADDEN_FAILURES.md`; the measured cause of the queue was an unanswered permissions dialog, not
    offline mode — which is supported, D38). `--keep-splash` is the escape hatch: the receipt still
    records what was there, and nothing is killed, for a run that wants the splash left as evidence.
    """
    parser.add_argument("--keep-splash", action="store_true",
                        help="leave the EA splash holders running once Madden is up, instead of killing "
                             "EALaunchHelper.exe/EALauncher.exe/EADesktop.exe; the result still records "
                             "what was there (the splash stays over the game, so drive nothing until it "
                             "is gone)")


def _preflight_flags(parser, load_stall=False):
    """`--no-preflight` on every job that acts on a live game, and `--load-stall` on a launching one.

    The preflight (M-1843; `MADDEN_PILOT.md` §5.7) reads the machine — EA Desktop's process, main
    window, `criticalOffline` field and offline mode, a leftover Mod Manager, the saves folder, the
    loaded-franchise record and the requested pack — and refuses a doomed run in seconds with one
    named cause. `--no-preflight` is the opt-out for a machine whose evidence is known to be
    wrong. `--load-stall` is the menu wait's cap on one unchanged frame (M-1865 Scope C).
    """
    parser.add_argument("--no-preflight", action="store_true",
                        help="skip the preflight checks (EA Desktop, leftover Mod Manager, saves folder, "
                             "loaded-franchise record, pack) instead of refusing a doomed run in seconds")
    if load_stall:
        parser.add_argument("--load-stall", type=float, default=jobs.LOAD_STALL,
                            help="seconds the pre-menu frame may stay identical before the launch hands "
                                 f"back instead of spending the rest of the budget on a load that is not "
                                 f"progressing (at least {jobs.LOAD_STALL_MIN}, default {jobs.LOAD_STALL})")


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--run-dir", help="where steps/, result.json and stop.json go "
                                          "(default data/pilot_runs/<YYYY-MM-DD_HHMMSS>_<job>/); "
                                          "spike jobs use it as the spike root "
                                          "(default data/spikes/<id>/)")
    common.add_argument("--dry-run", action="store_true", help="walk the route on a scripted fake Madden; touch no PC")
    ap = _Parser(prog="python3 -m tools.madden_pilot", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="job", required=True)
    s = sub.add_parser("launch", parents=[common], help="start Madden through the MMC Mod Manager with a pack")
    s.add_argument("--pack", default=jobs.DEFAULT_PACK)
    s.add_argument("--timeout", type=float, default=jobs.LAUNCH_TIMEOUT,
                   help="seconds to wait for Madden's window and first menu (a pack the game is not running "
                        "needs a copy of ModData first: allow ~10 minutes)")
    s.add_argument("--launch-grace", type=float, default=jobs.MANAGER_EXIT_GRACE,
                   help="seconds to keep waiting after MMCModManager.exe has exited with no Madden window "
                        f"(at least {jobs.MANAGER_GRACE_MIN}, default {jobs.MANAGER_EXIT_GRACE}): the manager "
                        "hands the launch to EA Desktop, so a manager that is gone means EA dropped it")
    s.add_argument("--launch-stall", type=float, default=jobs.LAUNCH_STALL,
                   help="seconds MMCModManager.exe may stay alive without writing anything before the launch "
                        f"stops as a hand-back naming the prompt it is waiting on (at least "
                        f"{jobs.LAUNCH_STALL_MIN}, default {jobs.LAUNCH_STALL}); most often the elevated "
                        "symlink step, which MMC reports as 'The operation was canceled by the user'")
    _direct_exe_flag(s)
    _preflight_flags(s, load_stall=True)
    _splash_flag(s)
    s = sub.add_parser("clone-save", parents=[common], help="copy a save to CAREER-TUNE-<name>")
    s.add_argument("--from", dest="src", default=jobs.BASELINE_SAVE)
    s.add_argument("--to", dest="dst", required=True)
    s = sub.add_parser("sim-season", parents=[common],
                       help="sim a CAREER-TUNE-* franchise forward (a CAREER-MU* managed save with --managed)")
    s.add_argument("--save", help="the CAREER-TUNE-* save (not needed with --resume: it is in the state)")
    s.add_argument("--managed", action="store_true",
                   help="allow a CAREER-MU* save (the canonical franchise) as well as CAREER-TUNE-*: it is "
                        "driven in place, CAREER-MUBASE stays refused, and the watcher must still be stopped")
    s.add_argument("--to", default="regular-season-end", help="'week N', regular-season-end or playoffs-end")
    s.add_argument("--no-quit", action="store_true", help="stay in the franchise after the savepoint")
    s.add_argument("--franchise", help="the franchise already loaded, e.g. TUNE-P2A: sim it in place "
                   "instead of going back to CURRENT FRANCHISES (the hub doesn't show the save name)")
    _preflight_flags(s)
    _sha_guard_flag(s)
    _step_flags(s)
    s = sub.add_parser("advance", parents=[common], help="advance a CAREER-TUNE-* franchise exactly one stop")
    s.add_argument("--save", help="the CAREER-TUNE-* save (not needed with --resume: it is in the state)")
    s.add_argument("--year", type=int,
                   help="the season this advance is walking: a save whose own header names another "
                        "year is refused before anything is loaded or pressed (M-4446 run-driver MED)")
    s.add_argument("--no-quit", action="store_true", help="stay in the franchise after the advance")
    s.add_argument("--franchise", help="the TUNE-* franchise already loaded: advance it in place")
    s.add_argument("--park-saves", action="store_true",
                   help="park every other save in Mu Saves Parked/<stamp>/ first, read the one tile "
                        "directly, and restore on exit")
    _preflight_flags(s)
    _sha_guard_flag(s)
    _step_flags(s)
    s = sub.add_parser("watch-game", parents=[common],
                       help="start a CAREER-TUNE-* season game and hold still while it is recorded")
    s.add_argument("--save", help="the CAREER-TUNE-* save (not needed with --resume: it is in the state)")
    s.add_argument("--to", default="kickoff",
                   help="kickoff, halftime for the supersim recipe, or supersim to hold on SUPERSIM_MENU")
    s.add_argument("--hold-seconds", type=int, default=60,
                   help="how long to press nothing once the segment starts (1-600)")
    s.add_argument("--pack", help="the pack the game was launched with; recorded in the result")
    s.add_argument("--franchise", help="the TUNE-* franchise already loaded: watch it in place")
    s.add_argument("--no-quit", action="store_true", help="leave the game/franchise open afterwards")
    s.add_argument("--ready-token", help="the mod-check driver's per-job ready-marker token")
    s.add_argument("--record-seconds", type=int,
                   help="record the hold (and so the segment it covers) with capture.capture, 1-"
                        f"{jobs.RECORD_MAX_S} s: started just before the half's last snap for "
                        "--to halftime, and stopped when the hold ends")
    _sha_guard_flag(s)
    _step_flags(s)
    s = sub.add_parser("boot-game", parents=[common],
                       help="launch Madden and boot to the user's pregame/kickoff, then hand JR the controls")
    s.add_argument("--save", required=True)
    s.add_argument("--pack", default=jobs.DEFAULT_PACK)
    s.add_argument("--to", default="pregame",
                   help="pregame (stop on the READY/readiness screen) or kickoff (also press READY, "
                        "wait out the blue EA loading wipe, and stop on the first opening-graphics "
                        "frame — or GAME_KICKOFF/GAME_PLAY_CALL if skipped; never kicks)")
    s.add_argument("--franchise", help="the TUNE-* franchise already loaded: must be the save's own tile (refused for CAREER-MU*)")
    s.add_argument("--managed", action="store_true",
                   help="allow a CAREER-MU* save (the canonical franchise) as well as CAREER-TUNE-*")
    s.add_argument("--no-launch", action="store_true", help="use the Madden that is already running")
    s.add_argument("--timeout", type=int, default=jobs.BOOT_GAME_TIMEOUT,
                   help=f"seconds for the pre-READY game-start chain, GAMEDAY to READY (default {jobs.BOOT_GAME_TIMEOUT}); "
                        f"on --to kickoff the broadcast intro after READY gets its own fixed "
                        f"{jobs.BOOT_INTRO_TIMEOUT}s allowance (measured ~87 s live)")
    s.add_argument("--launch-timeout", type=float, default=jobs.LAUNCH_TIMEOUT,
                   help="seconds for the launch half (Madden's window and first menu, at least "
                        f"{jobs.LAUNCH_MIN_TIMEOUT}); a pack the game is not running needs a copy of ModData "
                        f"first, so allow ~10 minutes (default {jobs.LAUNCH_TIMEOUT})")
    s.add_argument("--launch-grace", type=float, default=jobs.MANAGER_EXIT_GRACE,
                   help="seconds to keep waiting after MMCModManager.exe has exited with no Madden window "
                        f"(at least {jobs.MANAGER_GRACE_MIN}, default {jobs.MANAGER_EXIT_GRACE}); the "
                        "hand-back names the EA client with its own log tail instead of spending the rest "
                        "of --launch-timeout")
    s.add_argument("--launch-stall", type=float, default=jobs.LAUNCH_STALL,
                   help="seconds MMCModManager.exe may stay alive without writing anything before the boot "
                        f"hands back naming the prompt it is waiting on (at least {jobs.LAUNCH_STALL_MIN}, "
                        f"default {jobs.LAUNCH_STALL}); most often MMC's elevated symlink step, which reports "
                        "'The operation was canceled by the user' when the elevation is not approved")
    _direct_exe_flag(s)
    _preflight_flags(s, load_stall=True)
    _splash_flag(s)
    _sha_guard_flag(s)
    s.add_argument("--park-saves", action="store_true",
                   help="move every save but this one (and its autosave) into the sibling 'Mu Saves Parked/"
                        "<timestamp>/' before launching, so CURRENT FRANCHISES has one save to load; always "
                        "restored at the end (restore-saves if the run is killed)")
    s = sub.add_parser("restore-saves", parents=[common],
                       help="move a parked boot's saves back (crash recovery for boot-game --park-saves)")
    s.add_argument("--manifest", help="a park folder or its manifest.json (default: the newest unrestored "
                                      "park under the saves folder's sibling 'Mu Saves Parked/')")
    s.add_argument("--force-live-owner", action="store_true",
                   help="restore even when the park manifest's owner PID is still alive on this host")
    s = sub.add_parser("catch-up", parents=[common],
                       help="sim the real CAREER-* franchise one week at a time, waiting for the NFL mirror")
    s.add_argument("--save", required=True)
    s.add_argument("--to-week", type=int, help="stop once the save reaches this Mu week")
    s.add_argument("--dsn", help="the franchise database (default: DATABASE_URL, else the active franchise)")
    s = sub.add_parser("set-setting", parents=[common], help="walk a menu path and set a value")
    s.add_argument("--path", required=True)
    s.add_argument("--value", required=True)
    s.epilog = ("Needs a pack whose main menu has a Settings route: vanilla, or Mu Base with Mu Franchise "
                "Menu 1.1. Mu Test (Mu Franchise Only) has no main-menu Settings (audit-2 L2, M-0447). "
                "The job walks the game that is already running; launch that pack first.")
    s = sub.add_parser("verify-mods", parents=[common], help="run a check from checks/")
    s.add_argument("--check", required=True)
    s = sub.add_parser("draft-class", parents=[common],
                       help="import the staged draft class through Madden's own Week-1 import")
    s.add_argument("--season", type=int, required=True,
                   help="the draft season whose class is staged (data/draft/classes, e.g. 2029)")
    s.add_argument("--saves", help="Madden's saves folder (default: MADDEN_SAVES_DIR, else the standard "
                                   "Documents/Madden NFL 27/saves); the staged class is copied there as "
                                   "CAREERDRAFT-DRAFTCLASS")
    s = sub.add_parser("quit", parents=[common], help="quit the loaded franchise to the franchise list")
    s.add_argument("--franchise", help="the loaded franchise, e.g. TUNE-SPIKE (the hub doesn't show it)")
    s.add_argument("--allow-quit", action="store_true", help="quit a non-TUNE franchise (ask JR first)")

    st = sub.add_parser("step-start", parents=[common],
                        help="start a stepped run: one bounded step per CLI call, hand-back in between")
    st.add_argument("--mode", required=True, choices=step_advance.MODES)
    st.add_argument("--save", required=True)
    st.add_argument("--to", help="the run's target (watch-game: kickoff/halftime/supersim; "
                                 "sim-season: 'week N'/regular-season-end/playoffs-end)")
    st.add_argument("--pack", help="the pack the game was launched with; recorded in the state")
    st.add_argument("--franchise", help="the franchise already loaded (must be the save's own class)")
    st.add_argument("--managed", action="store_true",
                    help="allow a CAREER-MU* save for sim-season (CAREER-MUBASE stays refused)")
    st.add_argument("--boundary", default="action", choices=step_advance.BOUNDARIES,
                    help="the step granularity recorded in step_state.json (action today)")
    st.add_argument("--hold-seconds", type=int, help="watch-game's quiet hold after the segment starts")
    st.add_argument("--ready-token", help="the mod-check driver's per-job ready-marker token")
    _sha_guard_flag(st)
    sd = sub.add_parser("step-do", parents=[common],
                        help="run one guarded action against a stepped run (needs --run-dir)")
    sd.add_argument("--action", required=True, choices=step_advance.ACTIONS)
    sd.add_argument("--target", help="a screen (goto) or a label (confirm)")
    sd.add_argument("--key", help="up|down|left|right|z|c|escape|backspace|pgup|pgdn")
    sd.add_argument("--hold", type=float, help="a key/confirm hold in seconds (0.1-2.0)")
    sd.add_argument("--seconds", type=int, help="wait: 1-30")
    sd.add_argument("--until-change", action="store_true", help="wait until screen, clock or time_words change")
    sd.add_argument("--allow-space", action="store_true",
                    help="confirm: press Space on a frame holding --on-words (measured screens only)")
    sd.add_argument("--on-words", nargs="+", help="confirm --allow-space: the words the frame must hold")
    sd.add_argument("--max-steps", type=int, help="goto: 1-8 route presses")
    sd.add_argument("--kind", choices=step_advance.SIM_KINDS, help="sim-chunk: the advance unit")
    _sha_guard_flag(sd)
    ss = sub.add_parser("step-status", parents=[common],
                        help="read a stepped run's state and last handback; touches no PC")
    del ss  # its only argument is the common --run-dir
    sp = sub.add_parser("spike-start", parents=[common], help="start a guarded spike from a brief")
    sp.add_argument("--brief", required=True, help="the brief JSON (MADDEN_SPIKE_AGENT_PLAN section 2.2)")
    sp.add_argument("--id", help="the spike id (default: the brief's id)")
    sp = sub.add_parser("spike-look", parents=[common], help="capture and classify one frame")
    sp.add_argument("--brief", required=True)
    sp.add_argument("--id")
    sp.add_argument("--describe", action="store_true", help="also describe the frame with the vision model")
    sp = sub.add_parser("spike-key", parents=[common], help="press a key through the guard")
    sp.add_argument("--brief", required=True)
    sp.add_argument("--id")
    sp.add_argument("--name", required=True, help="a driver key name (arrows, z, c, backspace, ...)")
    sp.add_argument("--times", type=int, default=1)
    sp.add_argument("--hold", type=float, default=0.08)
    sp.add_argument("--describe", action="store_true")
    sp = sub.add_parser("spike-confirm", parents=[common], help="press Space on an allow-listed label")
    sp.add_argument("--brief", required=True)
    sp.add_argument("--id")
    sp.add_argument("--label", required=True)
    sp.add_argument("--describe", action="store_true")
    sp = sub.add_parser("spike-goto", parents=[common], help="walk the catalog routes to a screen")
    sp.add_argument("--brief", required=True)
    sp.add_argument("--id")
    sp.add_argument("--to", "--target", dest="target", required=True, help="the catalogued screen")
    sp = sub.add_parser("spike-record", parents=[common], help="record a clip and build its GIF and sheet")
    sp.add_argument("--brief", required=True)
    sp.add_argument("--id")
    sp.add_argument("--seconds", type=int, default=5)
    sp.add_argument("--fps", type=int, default=5)
    sp.add_argument("--note")
    sp = sub.add_parser("spike-check", parents=[common], help="run asset checks on a captured frame")
    sp.add_argument("--brief", required=True)
    sp.add_argument("--id")
    sp.add_argument("--check", action="append", help="a named check from the brief (repeatable)")
    sp.add_argument("--checkpoint", help="a named checkpoint from the brief")
    sp = sub.add_parser("spike-end", parents=[common], help="check and render the report, then back out")
    sp.add_argument("--brief", required=True)
    sp.add_argument("--id")
    sp.add_argument("--report", required=True, help="the report JSON the agent wrote")
    sp = sub.add_parser("spike-analyze", parents=[common],
                        help="the heavy after-run pass once Madden is closed")
    sp.add_argument("--brief", required=True)
    sp.add_argument("--id", help="the spike id (default: the brief's id)")
    return ap


def run_dir_for(job, given=None, dry_run=False):
    """One run directory per invocation. A second run started in the same second gets a suffix:
    the pilot numbers step PNGs from 1 in each process, so two runs sharing `steps/` would
    overwrite each other's frames (spike S-1 lost most of its in-game frames that way)."""
    if given:
        return Path(given)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    base = ROOT / "data" / "pilot_runs" / f"{stamp}_{job}{'_dry-run' if dry_run else ''}"
    out, n = base, 1
    while out.exists():
        n += 1
        out = base.with_name(f"{base.name}-{n}")
    return out


def dry_pilot(catalog, run_dir, args, out=print):
    start, intro = {"launch": ("MAIN_MENU", 2), "sim-season": ("FRANCHISE_LIST", 0), "quit": ("HUB_WEEKLY", 0),
                    "advance": ("FRANCHISE_LIST", 0), "catch-up": ("FRANCHISE_LIST", 0),
                    "watch-game": ("FRANCHISE_LIST", 0), "boot-game": ("BOOT_SPLASH", 0),
                    "set-setting": ("HUB_WEEKLY", 0),
                    "verify-mods": ("MAIN_MENU", 0)}.get(args.job, ("MAIN_MENU", 0))
    if args.job in ("sim-season", "advance", "watch-game", "boot-game") and getattr(args, "franchise", None):
        start = "HUB_WEEKLY"
    tiles = ["TUNE-SPIKE"]
    if args.job in ("sim-season", "advance", "catch-up", "watch-game", "boot-game") and args.save:
        tile = jobs.tile_name(args.save).upper()
        tiles = ["ALLUSER-AUTOSAVE", tile] + (["TUNE-SPIKE"] if tile != "TUNE-SPIKE" else [])
    fake = ScriptedMadden(catalog, start=start, tiles=tiles, intro=intro, out=out)
    pilot = Pilot(catalog, run_dir, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight,
                  loaded_state_path=None)
    pilot.dry_run = True
    navigate.send_notice = lambda message, title="Madden pilot": out(f"[dry-run] stop notice (not sent): {message}")
    return pilot, fake


def main(argv=None, out=print):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        # A usage error exits 1, never 2: 2 is `_exit_code`'s hand-back code and a mistyped flag
        # must not read as "resume the run dir" (M-1349 F9). --help's 0 passes through.
        return int(exc.code or 0)
    args._given = _given_flags(argv)
    if args.job.startswith("spike"):
        return _spike_main(args, out)
    if args.job in STEP_JOBS:
        why = _step_flag_refusal(args)
        if why:
            _stderr(why)
            return 1
    if args.job in STEP_JOBS and not getattr(args, "resume", None) and not getattr(args, "save", None):
        _stderr(f"{args.job} needs --save CAREER-TUNE-<name> (or --resume DIR for a stepped run)")
        return 1
    run_dir = run_dir_for(args.job, args.run_dir, args.dry_run)
    catalog = load_catalog()
    fmt = {k: v for k, v in vars(args).items() if v is not None}
    if args.job in ("sim-season", "advance", "catch-up", "watch-game", "boot-game") and args.save:
        fmt["tile"] = jobs.tile_name(args.save)
    real_notice = navigate.send_notice
    try:
        return _run(args, run_dir, catalog, fmt, out)
    finally:
        navigate.send_notice = real_notice          # dry runs swap it for a print


STEP_JOBS = ("watch-game", "sim-season", "advance")
STEP_VERBS = ("step-start", "step-do", "step-status")


def _step_flag_refusal(args):
    """Why this flag combination may not run (M-1349 MED-2/MED-5, JR 2026-11-13), or None.

    `--auto` is the old measured scripted route: it cannot continue a stepped session
    (`--resume`) and it cannot overwrite a run dir's evidence frames, so it starts a fresh run
    (a `--run-dir` that already holds `steps/` or a session is refused exactly as `step-start`
    refuses it). Both are refusals (exit 1) with the reason on stderr, before any run dir is
    made.

    `--year` is the batch advance's own season guard (audit-c1 M-4446 run-driver MED): a stepped
    session drives one action at a time and records the stop it reads, so the flag is refused
    rather than silently ignored there."""
    if getattr(args, "year", None) is not None and not getattr(args, "auto", False):
        return (f"{args.job}: --year is the batch advance's season guard (it refuses a save whose "
                f"own header names another year before any key), so it is refused on a stepped "
                f"session that records the stop it reads instead: pass --year with --auto or "
                f"drop it")
    if not getattr(args, "auto", False):
        return None
    if getattr(args, "resume", None):
        return (f"{args.job}: --auto runs the whole measured route in one process and cannot "
                f"continue a stepped session, so --auto --resume {args.resume} is refused: drop "
                f"--resume and pass a fresh --run-dir for --auto, or drop --auto to step the "
                f"session in {args.resume} one action at a time")
    given = getattr(args, "run_dir", None)
    if given:
        occupied = step_advance.occupied_reason(given)
        if occupied:
            return (f"{args.job}: --auto needs a fresh run dir: {occupied}. An --auto or "
                    f"stepped run dir is not resumable in place (its steps are the record); "
                    f"pass a new --run-dir")
    return None


def _run(args, run_dir, catalog, fmt, out):
    if args.job in STEP_VERBS:
        return _step_verb(args, run_dir, catalog, out)
    if args.job in STEP_JOBS and not args.auto:
        return _step_job(args, run_dir, catalog, out)
    if args.dry_run:
        out(f"[dry-run] {args.job}: {ROUTES[args.job].format_map(_Missing(fmt))}")
        out(f"[dry-run] run dir {run_dir}")
        pilot, fake = dry_pilot(catalog, run_dir, args, out=out)
    else:
        out(f"[pilot] {args.job}: run dir {run_dir}. Madden minimizes when it loses focus: keep Claude minimized "
            f"or on another monitor. Mouse to the top-left corner aborts.")
        pilot, fake = Pilot(catalog, run_dir), None
    if args.job in STEP_JOBS:
        # `--auto`: the batch caller's bounded route. A screen it will not press through is a
        # hand-back (handback.json, exit 2), never a crash in the middle of the loop (D4=A).
        pilot.handback_stops = True

    if args.job == "launch":
        kw = {}
        watcher = jobs.watcher_running
        if args.dry_run:
            kw = {"run": lambda argv: out(f"  run   {' '.join(argv)} (dry run: not started)"),
                  "madden_running": lambda: False}
            watcher = lambda: False  # noqa: E731 - a dry run neither probes nor restores
        result = jobs.launch(pilot, pack=args.pack, watcher=watcher, timeout=args.timeout,
                             launch_grace=args.launch_grace, launch_stall=args.launch_stall,
                             load_stall=args.load_stall, preflight=not args.no_preflight,
                             direct_exe=args.direct_exe, keep_splash=args.keep_splash, **kw)
    elif args.job == "clone-save":
        result = jobs.clone_save(pilot, src=args.src, dst=args.dst, dry_run=args.dry_run)
    elif args.job == "sim-season":
        watcher = jobs.watcher_running
        if args.dry_run:
            if jobs.watcher_running():
                out("[dry-run] WARNING: pipeline.watch_save is running; a live run would refuse")
            watcher = lambda: False  # noqa: E731
        result = jobs.sim_season(pilot, save=args.save, to=args.to, watcher=watcher, quit=not args.no_quit,
                                 franchise=args.franchise, managed=args.managed,
                                 preflight=not args.no_preflight,
                                 allow_changed_save=args.allow_changed_save)
    elif args.job == "advance":
        watcher = jobs.watcher_running
        if args.dry_run:
            watcher = lambda: False  # noqa: E731
        result = jobs.advance(pilot, save=args.save, watcher=watcher, quit=not args.no_quit,
                              franchise=args.franchise, preflight=not args.no_preflight,
                              allow_changed_save=args.allow_changed_save,
                              park=args.park_saves, year=getattr(args, "year", None))
    elif args.job == "watch-game":
        watcher = jobs.watcher_running
        if args.dry_run:
            if jobs.watcher_running():
                out("[dry-run] WARNING: pipeline.watch_save is running; a live run would refuse")
            watcher = lambda: False  # noqa: E731
        result = jobs.watch_game(pilot, save=args.save, franchise=args.franchise, to=args.to,
                                 hold_seconds=args.hold_seconds, pack=args.pack, watcher=watcher,
                                 quit=not args.no_quit, ready_token=args.ready_token,
                                 record_seconds=args.record_seconds,
                                 allow_changed_save=args.allow_changed_save)
    elif args.job == "boot-game":
        watcher = jobs.watcher_running
        kw = {}
        if args.dry_run:
            if jobs.watcher_running():
                out("[dry-run] WARNING: pipeline.watch_save is running; a live run would refuse")
            watcher = lambda: False  # noqa: E731
            kw = {"run": lambda argv: out(f"  run   {' '.join(argv)} (dry run: not started)"),
                  "madden_running": lambda: False, "manager_running": lambda: False}
        result = jobs.boot_game(pilot, save=args.save, pack=args.pack, to=args.to, franchise=args.franchise,
                                managed=args.managed, watcher=watcher, launch=not args.no_launch,
                                timeout=args.timeout, launch_timeout=args.launch_timeout,
                                launch_grace=args.launch_grace, launch_stall=args.launch_stall,
                                load_stall=args.load_stall, preflight=not args.no_preflight,
                                park=args.park_saves, direct_exe=args.direct_exe,
                                allow_changed_save=args.allow_changed_save,
                                keep_splash=args.keep_splash, **kw)
    elif args.job == "restore-saves":
        kw = {"force_live_owner": args.force_live_owner}
        if args.dry_run:
            kw.update({"dry_run": True, "watcher": lambda: False})
        result = jobs.restore_saves_job(pilot, park_dir=args.manifest, **kw)
    elif args.job == "catch-up":
        kw = {}
        if args.dry_run:
            try:
                running = jobs.watcher_running()
            except Exception:  # noqa: BLE001 - the dry run only reports the real check
                running = False
            if not running:
                out("[dry-run] note: pipeline.watch_save isn't running; a live catch-up would refuse")
            kw = {"watcher": lambda: True, "store": DryMirrorStore(),
                  "mode_for": lambda week: "CATCH_UP" if week <= REGULAR_WEEKS else "LIVE",
                  "week_reader": lambda path: fake.week}
        result = jobs.catch_up(pilot, save=args.save, to_week=args.to_week, dsn=args.dsn, **kw)
    elif args.job == "set-setting":
        result = jobs.set_setting(pilot, path=args.path, value=args.value)
    elif args.job == "verify-mods":
        result = jobs.verify_mods(pilot, check=args.check)
    elif args.job == "draft-class":
        result = jobs.select_draft_class(pilot, season=args.season, save_dir=args.saves,
                                         dry_run=args.dry_run)
    else:
        result = jobs.quit_franchise(pilot, franchise=args.franchise, allow_quit=args.allow_quit)
    out(json.dumps(result, indent=1, default=str))
    return _exit_code(result)


def _exit_code(result):
    """The CLI's one exit-code rule (plan D4=A): 0 done/ok/pass, 2 hand-back/unknown, 1 refused/stopped.

    `already_imported` is the draft-class job's third clean ending — the Week-1 hub no longer
    carries the card, so the season's class is settled and there was nothing to do — and it exits
    0 for the same reason `ok` does: a season driver may run the job every week."""
    status = (result or {}).get("status")
    return 0 if status in ("ok", "pass", "done", "already_imported") \
        else 2 if status in ("unknown", "handback") else 1


def _step_dry(catalog, args, out, state=None, screen=None):
    """The scripted Madden for a `--dry-run` step, rehydrated at the screen the state last saw.

    A stepped dry run is several CLI calls, and each one is a new process: the fake has to start
    where the last step left off, or the walk restarts at the franchise list. `step_advance`
    refuses a dry-run session without a driver (M-1281 M5), so this is not optional.

    The save's tile comes from the session (`step_start` recorded it), not from the current
    command's `--save`: `step-do` has no `--save` and `--resume` usually has none, so reading
    only `args.save` dropped the tile after the first call and a `confirm --target <tile>` could
    never land (M-1349 MED-4). The fake's own progress (highlight index, week, game clock) is
    carried in `step_state.json` under `dry_fake`.
    """
    state = state or {}
    tiles = ["TUNE-SPIKE"]
    save = getattr(args, "save", None) or state.get("save")
    if save:
        tile = jobs.tile_name(save).upper()
        tiles = ["ALLUSER-AUTOSAVE", tile] + (["TUNE-SPIKE"] if tile != "TUNE-SPIKE" else [])
    fake = ScriptedMadden(catalog, start=screen or "FRANCHISE_LIST", tiles=tiles, out=out)
    _restore_dry_fake(fake, state.get("dry_fake"))
    navigate.send_notice = lambda message, title="Madden pilot": out(
        f"[dry-run] stop notice (not sent): {message}")
    return {"driver": fake, "sleep": fake.sleep, "clock": fake.clock,
            "highlight_reader": lambda frame, labels, spec: fake.highlight}


def _dry_fake_payload(fake):
    """The scripted fake's own progress, small and JSON-able, for the next CLI call."""
    return {"screen": fake.screen, "idx": fake.idx, "year": fake.year, "week": fake.week,
            "game_quarter": fake.game_quarter, "game_seconds": fake.game_seconds,
            "progress_tabs": fake.progress_tabs}


def _restore_dry_fake(fake, payload):
    if not payload:
        return
    for key in ("year", "week", "game_quarter", "game_seconds", "progress_tabs"):
        if payload.get(key) is not None:
            setattr(fake, key, payload[key])
    if payload.get("screen"):
        fake.go(payload["screen"])
    if payload.get("idx") is not None and fake.options:
        fake.idx = min(int(payload["idx"]), len(fake.options) - 1)


def _persist_dry_fake(run_dir, driver):
    """Carry a dry run's fake state to the next `step-do` (MED-4)."""
    if driver is None or not hasattr(driver, "idx"):
        return
    state = step_advance.StepState.load(run_dir)
    if state is None:
        return
    state.set(dry_fake=_dry_fake_payload(driver))
    state.save()


def _step_verb(args, run_dir, catalog, out):
    """`step-start` / `step-do` / `step-status`: one bounded step per call, on disk (plan §2.2)."""
    if args.job == "step-status":
        if not args.run_dir:
            out(json.dumps({"status": "refused", "why": "step-status needs --run-dir DIR"}))
            return 1
        result = step_advance.session_status(run_dir)
        out(json.dumps(result, indent=1, default=str))
        return 0 if result.get("status") != "missing" else 1
    if args.job == "step-do" and not args.run_dir:
        out(json.dumps({"status": "refused",
                        "why": "step-do needs --run-dir DIR (the directory step-start made)"}))
        return 1
    kwargs = {}
    if args.dry_run:
        state = step_advance.StepState.load(run_dir)
        kwargs = _step_dry(catalog, args, out, state=state,
                           screen=(state.get("last_screen") if state else None))
    watcher = (lambda: False) if args.dry_run else jobs.watcher_running
    state = step_advance.StepState.load(run_dir)
    save = args.save if args.job == "step-start" else (state or {}).get("save")
    refusal = _clone_sha_guard(args, run_dir, save)
    if refusal:
        out(json.dumps(refusal, indent=1, default=str))
        return 1
    if args.job == "step-start":
        try:
            result = step_advance.start_step_session(
                args.mode, args.save, run_dir, target=args.to, pack=args.pack,
                managed=args.managed, boundary=args.boundary, hold_seconds=args.hold_seconds,
                ready_token=args.ready_token, franchise=args.franchise, catalog=catalog,
                watcher=watcher, dry_run=args.dry_run, **kwargs)
        except BaseException:
            _finish_sha(args, {"status": "crashed", "job": args.job, "run_dir": str(run_dir)})
            raise
    else:
        try:
            result = step_advance.execute_step(
                run_dir, args.action, target=args.target, key=args.key, hold=args.hold,
                seconds=args.seconds, until_change=args.until_change, allow_space=args.allow_space,
                on_words=args.on_words, max_steps=args.max_steps, kind=args.kind,
                catalog=catalog, watcher=watcher, **kwargs)
        except BaseException:
            _finish_sha(args, {"status": "crashed", "job": args.job, "run_dir": str(run_dir)})
            raise
    if args.dry_run:
        _persist_dry_fake(run_dir, kwargs.get("driver"))
    _finish_sha(args, result)
    out(json.dumps(result, indent=1, default=str))
    return _exit_code(result)


def _clone_sha_guard(args, run_dir, save):
    """The clone's sha guard on the stepped routes: the refusal to print, or None.

    A stepped session names the same CAREER-TUNE-* clone across several CLI calls (MADDEN_PILOT.md
    §5.9), so every call re-reads it: the first step and each resumed step refuses a clone another
    writer changed before it presses anything, and each step records the sha it left. The record
    and the receipt fields come from `jobs`' own guard, with this call's run dir and dry-run flag
    standing in for a pilot.
    """
    shim = _ShaShim(str(run_dir), bool(getattr(args, "dry_run", False)))
    setattr(args, "_sha_shim", shim)
    if not save:
        return None
    return jobs._guard_clone_sha(
        shim, save, jobs.saves_dir() / str(save),
        allow_changed_save=bool(getattr(args, "allow_changed_save", False)))


def _finish_sha(args, result):
    """Put the clone's sha on a stepped command's result and record what it left."""
    shim = getattr(args, "_sha_shim", None)
    if shim is not None:
        jobs._finish_save_sha(shim, result)


class _ShaShim:
    """What `jobs`' sha guard needs from a pilot: its run dir and whether it is a dry run."""

    def __init__(self, run_dir, dry_run):
        self.run_dir = run_dir
        self.dry_run = dry_run


def _step_job(args, run_dir, catalog, out):
    """The three jobs with no `--auto`: one step, then a hand-back (plan §8 D3=A).

    `--resume DIR` continues the run in DIR; otherwise a fresh `--run-dir` starts a session (which
    `step-start` itself refuses when the directory is already used, so a repeated command cannot
    overwrite a run's steps). A command whose job/save/target disagrees with the session in DIR is
    refused (M-1349 LOW-7): an `advance` must not step a `sim-season --managed` session.
    """
    if args.resume:
        run_dir = Path(args.resume)
    kwargs = {}
    if args.dry_run:
        state = step_advance.StepState.load(run_dir)
        kwargs = _step_dry(catalog, args, out, state=state,
                           screen=(state.get("last_screen") if state else None))
    watcher = (lambda: False) if args.dry_run else jobs.watcher_running
    runner = step_advance.StepRunner(run_dir, catalog=catalog, watcher=watcher, **kwargs)
    if runner.state is not None:
        mismatch = _step_mismatch(args, runner.state)
        if mismatch:
            result = {"status": "refused", "kind": "Argument", "why": mismatch,
                      "reason": mismatch, "session_dir": str(run_dir),
                      "mode": runner.state.get("mode"), "time": step_advance._now()}
            out(json.dumps(result, indent=1, default=str))
            return 1
    save = args.save if runner.state is None else runner.state.get("save")
    refusal = _clone_sha_guard(args, run_dir, save)
    if refusal:
        out(json.dumps(refusal, indent=1, default=str))
        return 1
    if runner.state is None:
        try:
            result = step_advance.start_step_session(
                args.job, args.save, run_dir, target=getattr(args, "to", None),
                pack=getattr(args, "pack", None), managed=bool(getattr(args, "managed", False)),
                boundary=args.boundary, hold_seconds=getattr(args, "hold_seconds", None),
                ready_token=getattr(args, "ready_token", None),
                franchise=getattr(args, "franchise", None), catalog=catalog, watcher=watcher,
                dry_run=args.dry_run, **kwargs)
        except BaseException:
            _finish_sha(args, {"status": "crashed", "job": args.job, "run_dir": str(run_dir)})
            raise
    elif runner.state.get("status") == "done":
        result = {"status": "done", "why": "the session already finished (result.json); "
                                           "start a new step-start for a new run",
                  "session_dir": str(run_dir), "mode": runner.state.get("mode")}
    else:
        try:
            result = runner.step_once()
        except BaseException:
            _finish_sha(args, {"status": "crashed", "job": args.job, "run_dir": str(run_dir)})
            raise
    if args.dry_run:
        _persist_dry_fake(run_dir, kwargs.get("driver"))
    _finish_sha(args, result)
    out(json.dumps(result, indent=1, default=str))
    return _exit_code(result)


def _step_mismatch(args, state):
    """Why this command must not step the session in `state`'s run dir (M-1349 LOW-7), or None.

    Only a flag the caller actually typed is compared: `--resume DIR` is meant to omit `--save`
    and `--to` (they live in the state), and the parsers' defaults must not count as a request.
    """
    given = getattr(args, "_given", set())
    mode = state.get("mode")
    if args.job != mode:
        return (f"this run dir holds a {mode} session, not {args.job}: resume it with "
                f"{mode}, or start a fresh --run-dir")
    save = state.get("save")
    if "save" in given and getattr(args, "save", None) and str(args.save).upper() != str(save).upper():
        return (f"this run dir holds a session for {save}, not {args.save}: resume it with "
                f"{save}, or start a fresh --run-dir")
    target = state.get("target")
    if "to" in given and getattr(args, "to", None) is not None and str(args.to) != str(target):
        return (f"this run dir holds a session whose target is {target!r}, not {args.to!r}: "
                f"start a fresh --run-dir for a different target")
    return None


def _given_flags(argv):
    """The long flags the caller actually typed (`--to`, `--save`, ...), not the parser defaults."""
    return {token[2:].split("=")[0] for token in argv if token.startswith("--")}


class _Missing(dict):
    def __missing__(self, key):
        return "{" + key + "}"


# --------------------------------------------------------------------------- spike jobs
def _stderr(message):
    print(message, file=sys.stderr)


def _spike_contract(job, **over):
    """The section 2.5 JSON shape: every key always present, extras merged in."""
    data = {"ok": True, "job": job, "machine": win.machine_name(),
            "step": 0, "steps_left": 0, "minutes_left": 0.0,
            "screen": None, "lines": [], "highlight": None, "png": None, "refused": None,
            "stopped": None}
    data.update(over)
    return data


def _vision_payload(described):
    return {"kind": described.kind, "title": described.title, "options": list(described.options),
            "selected": described.selected, "overlays": list(described.overlays),
            "warning": described.warning, "summary": described.summary,
            "model": described.model, "seconds": described.seconds}


def _with_guard(job, guard, result):
    data = _spike_contract(job)
    data.update(result)
    data["job"] = job
    if guard.description is not None:
        data["vision"] = _vision_payload(guard.description)
    elif guard.describe_error:
        data["vision"] = None
        data["vision_error"] = guard.describe_error
    return data


def _spike_exit(data):
    if not data.get("ok"):
        return 1
    stopped = data.get("stopped")
    if stopped and stopped != "ended":
        return 1                            # a successful last action that hit a cap
    if data.get("screen") == UNKNOWN and not data.get("refused"):
        return 2                            # a look that landed on an uncatalogued screen
    return 0


def _emit(data, out):
    out(json.dumps(data, indent=1, default=str))
    return _spike_exit(data)


def _fake_describe(png):
    return vision.ScreenDescription(kind="other", title="scripted frame", options=(), selected=None,
                                    overlays=(), warning=None, summary="dry run: no vision model",
                                    model="scripted", seconds=0.0)


def _spike_pilot(args, brief, catalog, run_dir):
    """A live Pilot, or a ScriptedMadden one for --dry-run (whose narration goes to stderr)."""
    if not args.dry_run:
        return Pilot(catalog, run_dir), None
    tiles = ["TUNE-SPIKE"]
    if brief.save:
        tile = jobs.tile_name(brief.save).upper()
        if tile not in tiles:
            tiles.insert(0, tile)
    fake = ScriptedMadden(catalog, start="FRANCHISE_LIST", tiles=tiles, out=_stderr)
    pilot = Pilot(catalog, run_dir, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight,
                  loaded_state_path=None)
    pilot.dry_run = True
    navigate.send_notice = lambda message, title="Madden pilot": _stderr(
        f"[dry-run] stop notice (not sent): {message}")
    return pilot, fake


def _spike_main(args, out):
    """Run one spike-* job and print exactly one JSON object (section 2.5)."""
    real_notice = navigate.send_notice
    try:
        return _spike_job(args, out)
    finally:
        navigate.send_notice = real_notice


def _spike_job(args, out):
    job = args.job
    try:
        brief = spike.load_brief(args.brief)
    except spike.BriefError as exc:
        return _emit(_spike_contract(job, ok=False, refused=str(exc)), out)
    if args.id and args.id != brief.id:
        return _emit(_spike_contract(job, ok=False,
                                     refused=f"--id {args.id} does not match the brief ({brief.id})"), out)
    root = Path(args.run_dir) if args.run_dir else ROOT / "data" / "spikes" / brief.id
    run_dir = root / "run"

    if job == "spike-analyze":
        describe_fn = _fake_describe if args.dry_run else (
            lambda png: vision.describe(png, backend=vision.heavy_backend()))
        result = spike.analyze(root, brief, run_dir, describe_fn=describe_fn,
                               running=(lambda: False) if args.dry_run else None)
        data = _spike_contract(job)
        data.update(result)
        return _emit(data, out)

    state_path = root / "state.json"
    if job != "spike-start" and not state_path.is_file():
        return _emit(_spike_contract(job, ok=False, refused="no spike state: run spike-start first"), out)
    catalog = load_catalog()
    pilot, fake = _spike_pilot(args, brief, catalog, run_dir)
    clock = fake.clock if fake is not None else time.monotonic
    describe_fn = _fake_describe if args.dry_run else vision.describe

    if job == "spike-start":
        guard, result = spike.start(brief, pilot, state_path, dry_run=args.dry_run,
                                    describe_fn=describe_fn, clock=clock,
                                    watcher=(lambda: False) if args.dry_run else None)
        if guard is None:
            return _emit(_spike_contract(job, **result), out)
    else:
        guard = spike.SpikeGuard(brief, pilot, state_path, clock=clock, describe_fn=describe_fn)
        if job == "spike-look":
            result = guard.look(describe=args.describe)
        elif job == "spike-key":
            result = guard.key(args.name, args.times, args.hold, describe=args.describe)
        elif job == "spike-confirm":
            result = guard.confirm(args.label, describe=args.describe)
        elif job == "spike-goto":
            result = guard.goto(args.target)
        elif job == "spike-record":
            result = guard.record(args.seconds, args.fps, note=args.note)
        elif job == "spike-check":
            result = guard.check(checkpoint=args.checkpoint, checks=args.check)
        else:
            result = spike.end(brief, guard, args.report, run_dir)
            (root / "result.json").write_text(json.dumps(result, indent=1, default=str),
                                              encoding="utf-8")
    return _emit(_with_guard(job, guard, result), out)


if __name__ == "__main__":
    sys.exit(main())
