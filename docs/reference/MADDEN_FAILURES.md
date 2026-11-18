# Madden pilot failures

The pilot's failures are not a hundred different bugs. They are a few dozen **signatures** that
recur, and every session used to re-diagnose them from zero. This is the index of them: what
each one looks like, why it happens, what to do about it, and which run dir, board message or
commit closed it.

`data/pilot_runs` on 2026-11-17 **05:05** held **383 dirs** (the corpus grows while a live session
runs, so treat these as a snapshot; the tool prints the live numbers):

| what the dir holds | count | minutes |
|---|---|---|
| `result.json`, `status: ok` | 193 | 98.4 |
| `result.json`, not ok (`stopped` 76, `handback` 23, `refused` 7) | 106 | 164.5 |
| `stop.json` only — no `result.json` written | 8 | (unrecorded) |
| `handback.json` only, `kind: StepHandback` (a stepped session starting; **not** a failure) | 1 | — |
| no record at all — the run was killed before it wrote one | 75 | (unrecorded) |
| not a run dir — a hand-made probe or capture folder, counted apart | 2 | — |

So the failures cost **more time than the successes**: 164.5 minutes against 98. At the
brief's own 04:30 reading it was 147.8 against 98.4, and the gap has only widened. That is the
number this index exists to bring down.

## 1. Using the index

```bash
python3 -m tools.madden_failures                      # the table
python3 -m tools.madden_failures --since 2026-11-16    # only runs from that day (or a run dir)
python3 -m tools.madden_failures --json                # machine-readable rows
python3 -m tools.madden_failures --check               # exit 1 if a signature has no row here
```

From a worktree the run dirs are not there (they are git-ignored and live in the main checkout),
so point it at them: `--root /home/jrereyi/Project-Mu/data/pilot_runs`.

The tool reads every run dir's `result.json`, `handback.json` or `stop.json`, normalises each
failure into a **signature** (`kind` plus the reason with the volatile parts masked — window
titles, seconds, counts, save and tile names, WSL pids, paths, header dicts — so `after 600s`
and `after 300s` are one signature), and groups by it. For each signature it prints the count,
first and last seen, the minutes burnt, the newest example run dir and its frame, and **the row
below** (it parses the table in §2, keyed by the `Key` column). A signature with no row prints
`unclassified — investigate` and makes `--check` exit non-zero.

**The ritual** (also one line in `MADDEN_PILOT.md` §5.6 and `.claude/skills/madden/SKILL.md`):
before debugging a stop or a handback, run
`python3 -m tools.madden_failures --since <your wave's day>`. If your signature is in the table,
start from its cause and fix instead of re-deriving them. If it is unclassified, add a row here
(keyed by the class key in `tools/madden_failures.py`, or hand it to the docs builder) and cite
the index in your board NOTICE.

The `Seen` column is the corpus count at seeding (2026-11-17 05:05); the tool prints the live number.
A `—` there means the row was added after the seeding and no seeded run carries its signature yet.

## 2. The index

| Key | Symptom | Seen | Cause | Fix | Evidence | Status |
|---|---|---|---|---|---|---|
| `incomplete-run` | `incomplete · no result/stop/handback record (the run was killed)` | 73 | the run's process died before it wrote a record: an operator Ctrl-C, a WSL or tmux/session death, a killed window | nothing in the pilot to fix; the dir and its `steps/` are the only evidence, and the index names it so a killed run is never read as a stop | `2026-11-10_021341_sim-season` (steps only); newest `2026-11-17_042851_boot-game` | OPEN — not a stop. A count this high means runs are being killed, not stopping: check which session owned them |
| `driver-vsock` | `driver failed: win_agent printed no JSON (WSL vsock accept4 failed)` | 16 | the WSL↔Windows interop relay dies mid-call (`<3>WSL (pid - ) ERROR: UtilAcceptVsock:281: accept4 failed 110`), so no JSON comes back and the pilot has no screen | a **read-only** retry (`windows`/`focus`/`look`/`kill`, 3 tries, 4 s backoff, never `key`) is in flight with `builder-34`; the `.wslconfig`/sysctl side is JR's machine step | `2026-11-13_171406_launch`; `WSL_VSOCK_INTEROP.md` (`de6199c6`); M-1838 | FIXED as far as code goes (`187c2e21`, `builder-34`): the read-only retry is on main, not yet seen in a live run; the machine settings in `WSL_VSOCK_INTEROP.md` §6 are still JR's |
| `unrecognised-screen` | `unrecognised screen for <count> looks` | 12 | Windows OCR reads a frame the catalog has no anchor for — a faded or scrolling row, an overlay, a presentation card — so every look is UNKNOWN | capture the frame, classify it, add a `catalog.json` entry (the spike flow, `MADDEN_PILOT.md` §8) | `2026-11-16_140551_quit/steps/0021_UNKNOWN.png`; M-1793 (WEEK A), M-1801 (the primetime card) | FIXED (`3c5c11db`, `builder-37`, 2026-11-17): replaying all 8,944 saved looks leaves **9 of the 12 runs fully classified** and the 24 frames still UNKNOWN are loads and overlays, not screens — `TITLE_SCREEN` gained the `SPORTS / PRESS ANY BUTTON` reading (6 frames change class, no others) and `catalog["unknowns"]` names `MADDEN_LOAD_ART`, `SIM_ADVANCING`, `NEWS_LOAD`, `PREPARING_GAME`, `LAUNCHER_CONSOLE`, `PROBE_OVERLAY`, `MENU_FRAGMENT`, `OPENING_GRAPHICS`, `MAIN_MENU_OTHER_MODE`, `PRACTICE_TYPE`, `DESKTOP_WINDOW` and `BLANK_FRAME` in the stop (`unknown_signature`/`unknown_reason`) without ever classifying them; `MADDEN_PILOT.md` §3.1 is the table and `tests/test_madden_pilot_catalog_coverage.py` the proof |
| `driver-no-window` | `driver failed: no window matches <window>` | 8 | the game window is genuinely not there: never started, was closed, or crashed | no fix should hide it — there is nothing to press. Check `Madden27.exe` and the launch rows | `2026-11-13_160330_launch/steps/0004_ACCOUNT_ERROR.png` | BY DESIGN (an honest stop) |
| `driver-no-json` | `driver failed: win_agent printed no JSON` | 0 | the driver returned nothing and the reason carried no vsock marker — a different interop or driver death with the same shape | nothing to do yet: no run in the 2026-11-17 corpus reaches this row (the vsock row catches all 16 no-JSON stops), and it exists so a bare no-JSON failure is never swallowed by the vsock class | none in the corpus; the class is the fallback under `driver-vsock` | OPEN — no instance yet, kept so the class cannot hide |
| `driver-not-foreground` | `driver failed: <window> is not the foreground window after refocusing` | 8 | another window held the foreground — most often MMC's elevated `Frosty Mod Manager … (Madden NFL 27™)`, which `find_window` used to accept as the game | `find_window` keeps only `Madden27.exe`'s own window and the refocus retries (`beb31976`) | `2026-11-10_022348_sim-season` | FIXED (`beb31976`) — last seen 2026-11-10, before the fix |
| `launch-no-window` | `no <window> window after <seconds>` | 7 | **three causes behind one string** — see §3: EA Desktop stuck `criticalOffline`, MMC's elevated symlink step never approved (the manager alive on a modal), or the manager still copying a pack (~4.3 GB) | (a) restart EA from the tray and confirm the game is launchable; (b) approve the elevation or run MMC as administrator; (c) wait — the manager is working | `2026-11-16_133244_boot-game` (**no frame: the pilot never saw a screen**); M-1783, M-1838 | OPEN — `--launch-grace` names (a) with EA's own log tail (`a20e69a6`) and `--launch-stall` names (b) (`187c2e21`, `builder-34`), both on main; the EA client itself is JR's restart, and the preflight is queued (M-1843) |
| `mmc-moddata-leftover` | `MMC Mod Manager is alive but has made no progress for <seconds>` — and, behind it, one leftover tree that showed up as three different-looking failures: an elevation cancel, a **false mod error** on the *next* apply (`One or more errors occurred while attempting to load the following mod: Commanders EA Sign Removal Attachment Mod`, though every `.fbmod` parsed), and an NRE at 4.0 GB | — | the symlink script is run **elevated** and the elevation was not approved, so `FrostyModExecutor.RunSymbolicLinkProcess` reports `The operation was canceled by the user` and MMC leaves `ModData\<pack>` as an **empty skeleton** (`0 files, 0 links`); the leftover skeleton then makes the *next* apply lie or die part-way. The cause is the leftover tree, not the pack's content — the same pack minus ours is JR's working `Mu Base` | tell a real apply from a skeleton by `ModData\<pack>`: a real one is ~**326 links / 60 files / 4.3 GB**, the same shape as `ModData\Mu Base`; an empty or partial skeleton is **deleted and the apply retried** (MMC rebuilds it on the next launch, `Mu Base` and `ModData\Mu Base` are never written). `--launch-stall` (240 s) ends the wait and names the elevation to approve | `data/facescan/cohorts/buf_12/live_run_report.md` §6, §10 (attempts 1–4, the skeleton, the fix), M-1859; the 20-minute hang is M-1838 / `2026-11-17_032332_boot-game`; `LAUNCH_STALL` in `jobs.py` (`builder-34`) | OPEN — the cap is on main; **no run dir carries this signature yet** (the corpus' 8 `no window` hand-backs predate it), so a stop naming it is new, not a regression |
| `resume-game-prompt` | `no route from RESUME_GAME_PROMPT to FRANCHISE_LIST` — a `boot-game` hand-back whose `screen` is `RESUME_GAME_PROMPT`, `next` reading *choose RESUME to continue the game it left unfinished, or DELETE to discard it; the pilot presses neither* | 1 | the franchise's last game was left **unfinished**, so the load raises `Would you like to resume your Franchise game?` under `WARNING: If you do not resume your game, all progress will be lost.` with RESUME / DELETE. A `--to kickoff` run stops *inside* a game and is then killed, leaving `INGAME-RESUMEDATA` behind — every one of those runs can raise it on the next load | **it is a screen, not a defect.** The safe answer is **RESUME** (continue the game it left unfinished — never start over); DELETE discards the *suspended game*, not a save. No job presses either (RESUME re-enters a game Project Mu did not start, DELETE destroys the state a capture came to look at), so the hand-back names the dialog and JR answers it | run dir `2026-11-17_045353_boot-game` (`handback.json` 04:55:29, `steps/0006_RESUME_GAME_PROMPT.png`); `catalog.json`'s `RESUME_GAME_PROMPT` (`confirm_ok: []`, both labels `never_select`); live report §11 (JR pressed DELETE, `INGAME-RESUMEDATA` gone); M-1859 | BY DESIGN (a catalogued screen; the pilot hands back rather than guess) — the habit it teaches is that a `--to kickoff` run leaves the prompt behind |
| `week-header-unreadable` | `can't read the week header (2026. WEEK N) on the hub` (and `the hub has no week header and the week is unknown`, `can't read the week from the hub or the save`) | 6 | Windows OCR mangles the header digit (`WEEK 4` → `WEEK a`) or the hub carries no header at all | `header_band` reads the digit from the pixels instead of the OCR text (`ab9127f2`, `a9d7532f`); a bye week's hub is read from whichever tab the run opened on | `2026-11-13_audit-cp_L3c_kickoff/steps/0004_HUB_WEEKLY.png`; M-1790, M-1793 | FIXED for the mangled digit (`ab9127f2`); the no-header cases are the bye and offseason rows |
| `no-route` | `no route from <screen> to <screen>` | 5 | the catalog has no path between the two — e.g. `quit` from a live game (`GAME_PLAY_CALL` → `FRANCHISE_LIST`) is `watch-game`'s QUIT GAME route, not `quit`'s | leave a live game with `watch-game`, or back out to the hub first | `2026-11-14_074636_quit/steps/0002_GAME_PLAY_CALL.png` | OPEN — a route gap, not a crash; each pair needs its own route |
| `forbidden-quit-franchise` | `Forbidden · refusing to quit franchise (unknown)` | 4 | the safety guard: quitting writes `<save>-AUTOSAVE`, and the loaded franchise's class could not be read | close the game instead, or pass `--franchise TUNE-<tile>` only when it is true | `2026-11-13_041109_ingame-quit3`; `ce711031` | BY DESIGN (the guard) |
| `highlight-did-not-move` | `moving the highlight to <label> left <screen> for <screen>` | 4 | a press landed but the screen changed into one the route did not expect (READY → UNKNOWN, SIMULATE DRAFT → DRAFT_HUB) | the pilot stops rather than pressing again; the landing screen needs a catalog row or the route a new hop | `2026-11-12_210824_boot-game/steps/0054_UNKNOWN.png` | OPEN |
| `advance-week-highlight` | `moving the highlight to ADVANCE WEEK left HUB_GAMEDAY` | 4 | the confirm left the hub into `ADVANCE_MENU` or another tab and the landing read UNKNOWN — most often because the hub itself was misread (its tab row OCRs `ROSTER`) | the wildcard `*ROSTER*` tab-row anchor and per-tab hub words (`a3d5f0da`, M-1790) | `2026-11-10_043424_sim-season/steps/0025_UNKNOWN.png` | FIXED (`a3d5f0da`) — last seen 2026-11-10 |
| `tile-not-found` | `couldn't find the <save> tile in CURRENT FRANCHISES` | 3 | the tile name OCRs wrong (`TUNE-NF1` → `TUNE-NFI`, `TUNE-P4A` → `TUNE-UA`), or the list is stale (tiles for saves no longer on disk, a clone made while it was up) | name clones in **letters only** (no `0`/`O`, `1`/`I`); `boot-game --park-saves` leaves one tile to read (`MADDEN_PILOT.md` §5.1); the list rebuilds on the main-menu round trip | `2026-11-13_110927_sim-season/steps/0010_FRANCHISE_LIST.png` | OPEN — the naming rule and `--park-saves` remove most of the search; the OCR misread remains |
| `autosave-name-truncated` | **no stop names it.** `result.json` shows `written: {"save": false, "autosave": false}` / `autosave_written: false` while the hub week did move, and the saves folder holds a `<save with its last characters cut>-AUTOSAVE` that is not `<save>-AUTOSAVE` | — | Madden truncates a long clone name when it writes the autosave: `CAREER-TUNE-PTUNE-FACES` (23 characters) wrote **`CAREER-TUNE-PTUNE-FACE-AUTOSAVE`** — 31 characters, `FACE` not `FACES` — so `<save>-AUTOSAVE` no longer pairs with the save, and everything that pairs them silently misses it: the autosave copy over the named save, `--park-saves` / `_sole_tile_load`'s `{save, save-AUTOSAVE}` allow-list, and the `written` block | name clones short. The measured cap is **31 characters for the autosave name**, i.e. `<save>` ≤ **22**; the live report's conservative rule is ≤ 20 (`CAREER-TUNE-BUFFACE` is 21). **Check:** after a run, the saves folder holds `<save>` and exactly `<save>-AUTOSAVE`, and `result.json`'s `written` block is not all-false | `data/facescan/cohorts/buf_12/live_run_report.md` §18 (the truncation, the naming rule) and §19 (the stray file deleted); `jobs.py` pairs `f"{save}-AUTOSAVE"` (`_park_saves`, `_sole_tile_load`, the `written` blocks) | OPEN — a naming rule, not a code defect; **no class**, because no stop or hand-back carries it, so there is no signature for `--check` to flag |
| `highlight-missing` | `couldn't highlight <label> on <screen>` | 3 | neither the selection nor the target label read on the frame, so `highlight()` stops instead of moving the cursor blind | nothing to fix in the guard: the screen needs its own anchor or `unreadable_selection` rule | `2026-11-12_231400_boot-game/steps/0051_GAME_PREGAME_READY.png` | BY DESIGN (the guard) |
| `goto-timeout` | `goto <screen> timed out on <screen>` | 3 | the target does not exist on that frame — on a bye week the Weekly Hub *is* `HUB_BYE`, so chasing `HUB_WEEKLY` ping-pongs; `HUB_OTHER` is not catalogued | the bye rule reads the week from whichever tab opened; `HUB_OTHER` is a coverage gap | `2026-11-12_202138_sim-season/steps/0062_HUB_BYE.png` | OPEN — the bye case is handled; `HUB_OTHER` is `builder-37`'s coverage |
| `idle-timeout` | `still on <screen> after <count> tries toward <target>` (a stop), a step hand-back `stall: two identical looks on <screen> changed nothing`, or `waited <seconds> for <what>, still on <screen>` | — | the **no-progress counters**: `navigate.Pilot.goto` adds one to `same` per look that returns the *same screen as the previous look* (reset to 0 the moment the screen changes, bounded by the catalog's `repeat` + `stuck_limit`); the step engine calls two identical looks a stall; and `framediff`'s 64-bit average hash with `CHANGED_THRESHOLD` = 6 bits is the cheap *has the picture changed?* test the loops use, so "same screen" and "same picture" answer the same question. A `waited` stop is the same question asked with a clock instead of a counter | **a real hang**: the same *readable* screen comes back look after look while presses have no effect — a swallowed press, a modal nobody can see, a lost foreground. **Not** a hang: a slow scene reads UNKNOWN, which does **not** increment `same` (`goto` sleeps, and Backs out after 4 in a row), and any real change resets the counter — so a load, an intro or a cutscene is waited out, not timed out. For a `waited` stop, check whether the `steps/*.png` were changing before re-running | `tools/madden_pilot/navigate.py` (`same`, `stuck_limit`), `step_advance._look_stalled` / `_stall_handback` (M-1349 MED-3), `framediff.CHANGED_THRESHOLD`; no instance in the corpus | OPEN — no instance yet, kept so the first one is named rather than re-diagnosed (as `driver-no-json` is); a `still on` stop is a real hang until a frame shows otherwise |
| `week-did-not-move` | `the header didn't move the week off <header>` | 3 | a swallowed press, or a phase whose header has no week number (`SUPER BOWL`, `PRO BOWL`) was treated as a week | read the stop from the save and stop as Stuck rather than re-press (`advance`'s stop naming, `MADDEN_PILOT.md` §5) | `2026-11-10_103511_sim-season/steps/0053_HUB_WEEKLY.png` | OPEN |
| `screen-wait-timeout` | `screen still unrecognised after <seconds> waiting for [<screens>]` | 3 | the same OCR gap as `unrecognised-screen`, inside a `wait_for`: the expected screen set never reads | the frame is saved before the stop — classify it and add the entry | `audit-visual-supersim-0806e87/steps/0072_UNKNOWN.png` (an audit's own run dir, no timestamp prefix) | OPEN — same fix path as `unrecognised-screen` |
| `manage-rosier-hub` | a hub look goes UNKNOWN while the tab row OCRs `MANAGE ROSIER`, so the run can stop as `unrecognised screen for <count> looks` or `screen still unrecognised after <seconds>` | — | the highlighted tab's own label is read as `MANAGE ROSIER` (the `T` as `I`), and the hub's tab-row anchor `*ROSTER*` does not cover it. The frame **is** a hub, so it is an anchor gap, not a new screen | **`f092828d` (`builder-39`)**: HUB_WEEKLY's tab-row anchor is the wildcard `*ROS*ER*`, which accepts `ROSIER`, `ROSTER`, `MANAGE ROSTER` and the glued `MANAGEROSTER`, and still demands the literal `ROS` and a final `ER` (so `PROSPECTS`, `CROSS` and a bare `ROS` do not match); replayed over all 8,332 saved looks it changes exactly that one frame (UNKNOWN to HUB_WEEKLY) and no other frame | `MADDEN_PILOT.md` §3.1 (the 38 residuals); M-1863 §3, M-1865; 2 frames in builder-37's 8,944-look replay; `tools/madden_pilot/catalog.json` (`HUB_WEEKLY`'s `line_is`) | FIXED (`f092828d`, `builder-39`) — the frame classifies as a hub; still no class, because nothing in `stop.json` or `handback.json` carries it |
| `profile-unavailable-title` | the title goes UNKNOWN when Windows OCR reads only its `PROFILE UNAVAILABLE` footer and none of `PRESS ANY BUTTON` | — | the same words are drawn on other frames, so a reading keyed on the footer alone would claim hubs as well as the title | **`f092828d` (`builder-39`)** settled it the safe way: these frames are the boot **load art**, not the title, so they gained the `EA_PROFILE_LOAD` **unknown signature** (`catalog["unknowns"]`) — named in a stop (`[EA_PROFILE_LOAD: …]`) and never classified, so no key can ever be pressed on one; the title itself still needs `PRESS ANY BUTTON` or the clean whole `MADDEN` word, and `quit`'s `confirm_needs` already accepts `PROFILE UNAVAILABLE` there | `MADDEN_PILOT.md` §3.1; M-1863 §3 (*a reading would also claim hubs*), M-1865; `tools/madden_pilot/catalog.json` (`unknowns.EA_PROFILE_LOAD`) | FIXED (`f092828d`, `builder-39`) — three `PROFILE UNAVAILABLE` load frames gained the signature in the corpus replay and no other frame changed class; still no class, because a load is named, never classified |
| `next-week-did-not-move` | `NEXT WEEK didn't move the header off <header>` | 2 | as `week-did-not-move`, on the `ADVANCE_MENU` confirm | as `week-did-not-move` | `2026-11-10_023615_sim-season/steps/0015_HUB_WEEKLY.png` | OPEN |
| `franchise-phase-not-week` | `boot-game: the franchise is not at a regular-season game week` | 2 | correct for a playoff or offseason save (`WILDCARD`, `STAFF WEEK`) — and also what a mangled `WEEK a` looked like | `ab9127f2` reads the digit from pixels; the hand-back for a phase save is designed | `2026-11-16_135843_boot-game/steps/0022_HUB_WEEKLY.png`; M-1793 | FIXED for the digit (`ab9127f2`); the phase hand-back is BY DESIGN |
| `advance-week-missing` | `couldn't highlight ADVANCE WEEK on HUB_GAMEDAY` | 2 | the selection border is not read on the hub (a light panel merging with the row), so the guard refuses | no fix yet; needs the hub's own frame | `2026-11-10_130335_advance/steps/0045_HUB_GAMEDAY.png` | OPEN |
| `driver-no-windows-python` | `driver failed: Windows Python not found (MU_WIN_PYTHON)` | 3 | the MuPilot venv (`C:\Madden27Modding\MuPilot\venv`) is missing — a rebuilt machine or a different drive | install `tools/madden_pilot/requirements-win.txt` into that venv, or set `MU_WIN_PYTHON` | `2026-11-14_074545_quit` | ENV — nothing can be driven without it; the message names the path |
| `refused-mmc-missing` | `couldn't start Madden with the MMC Mod Manager (path not found)` | 2 | the manager folder was not on disk — MMC reinstalled under a different version folder | point `MMC_MOD_MANAGER_EXE`/`MMC_MANAGER_DIR` at the current folder; the job runs the manager from its own folder (`3ef55a16`) | `2026-11-14_071936_boot-game` | FIXED (path/version); the refusal itself is BY DESIGN |
| `refused-mmc-open` | `MMCModManager.exe is already open` | 1 | a second `start` only focuses the open manager, so the pack is never applied — and two managers race over `ModData` | close MMC first; the refusal is the fix (`3ef55a16`). This instance was `tier-t-live-3`'s hung manager (M-1838) | `2026-11-16_082646_boot-game`; M-1841 | BY DESIGN (a refusal) |
| `refused-watch-save-running` | `pipeline.watch_save is running` | 1 | a `CAREER-TUNE-*` clone keeps the real franchise's LeagueID, so the watcher would ingest it | stop the watcher for a pilot run | `2026-11-12_200716_sim-season` | BY DESIGN (a guard) |
| `refused-save-missing` | `no save <save> in the saves folder` | 1 | the save is not on that seat's disk, or `MADDEN_SAVES_DIR` names another folder | check `MADDEN_SAVES_DIR` and the seat (Seat 2 is tabled, M-1781) | `2026-11-14_065333_clone-save` | BY DESIGN (a refusal) |
| `refused-not-tune-save` | `only CAREER-TUNE-* saves are booted into` | 1 | an absolute path was passed where a save *name* belongs | pass `--save CAREER-TUNE-<name>`, never a path | `2026-11-14_092055_boot-game` | BY DESIGN (a refusal) |
| `refused-bad-to` | `--to must be kickoff or halftime or supersim` | 1 | a misspelled `--to` (`supersim-menu`) | `--to supersim` | `2026-11-12_162829_watch-game_dry-run` | BY DESIGN (an argument check) |
| `forbidden-space-title-screen` | `Forbidden · Space on TITLE_SCREEN outside confirm_on` | 1 | the title screen's own prompt was not on the frame, so the press was refused | the `confirm_needs` rule (`PRESS ANY BUTTON` / `PROFILE UNAVAILABLE`) — a logo-only frame gets no key | `2026-11-10_013418_sim-season/steps/0001_TITLE_SCREEN.png` | BY DESIGN (the guard) |
| `forbidden-not-allowed-confirm` | `Forbidden · 'CONTRACTS' isn't an allowed confirm on HUB_ROSTER` (the generic `'<label>' isn't an allowed confirm on <screen>`) | 1 | the press named a row the screen's `confirm_ok` does not allow: on `HUB_ROSTER` only `INJURY REPORT` (and since builder-44 the unreadable `ROSTER` row, by geometry) may be confirmed, while `ADJUST LINEUP`, `CONTRACTS`, `DEPTH CHART`, `TEAM SALARY` and the rest open edit, trade or contract surfaces. The refusal is the guard working — a walk planned or hand-pressed a row the catalog refuses | **the safe next step is to open the list you actually wanted:** `ROSTER` opens the team's full roster list (`ROSTER_LIST`, the only route to a healthy player — Batch A), which is confirmed by the selection rectangle between `ADJUST LINEUP` and `CONTRACTS`, never by its own label; `INJURY REPORT` opens the injury list. `CONTRACTS` and `DEPTH CHART` stay refused (a contract surface and an editor), so a session that needs one of them needs a measured route of its own, not a press | `2026-11-17_playeredit_list/steps/0001_HUB_ROSTER.png` (tier-t-capture's route walk, M-1892); `MADDEN_PILOT.md` §3 `ROSTER_LIST` and §4's roster route; `builder-44` | BY DESIGN (the guard) — the row names a missing route, never a missing press |
| `confirm-on-wrong-screen` | `confirm_on expected <screen>, on <screen>` | 1 | the confirm found its label on a screen it should not be on — a stale look | every confirm re-reads its frame first; this one was not reproduced | `2026-11-10_042440_sim-season/steps/0009_HUB_GAMEDAY.png` | OPEN — one instance |
| `advance-menu-selection` | `couldn't highlight FORCE ADVANCE on ADVANCE_MENU` (and `highlight on ADVANCE_MENU is 'READY TO ADVANCE', not 'FORCE ADVANCE'`) | 2 | an all-user league cannot use READY TO ADVANCE, and its unread border reads the same as FORCE ADVANCE's, so Space closed the menu without moving the week | pin the selection by position: three Ups clamp on the top item, then one Down (measured rule, `MADDEN_PILOT.md` §5) | `2026-11-10_023000_sim-season`, `2026-11-10_023524_sim-season` | FIXED (the position pin) — last seen 2026-11-10 |
| `in-game-escape-no-pause` | `watch-game: Escape didn't reach the pause menu (QUIT_GAME_CONFIRM)` | 1 | a live play cannot be paused; the job bounds its Escapes and stops rather than pressing again | pause only between plays, and wait for the dead ball first | `2026-11-13_041208_ingame-quit1/steps/0007_QUIT_GAME_CONFIRM.png` | BY DESIGN (bounded) |
| `driver-elevated-window` | `driver failed: refusing window <window>: elevated=True` | 1 | the first window match was MMC's **elevated** `Frosty Mod Manager … (Madden NFL 27™)`, not the game | `find_window` keeps only `Madden27.exe`'s window and drops an elevated other-program match (`beb31976`) | `2026-11-13_145404_launch` | FIXED (`beb31976`) — last seen 2026-11-13, before the fix |
| `driver-mouse-corner` | `driver failed: abort: mouse is in the top-left screen corner` | 1 | JR's abort gesture: the mouse was parked in the top-left corner | move the mouse off the corner before a run | `2026-11-10_020350_quit` | BY DESIGN (the abort gesture) |
| `test-env-only` | not a pilot signature — the offline suite's known environment failures | — | `tests/test_weekly_capture.py::RunTest` still reaches a real database (the live-DB guard fires in every `-m "not integration"` run), and the teleport/snapshot tests need git-ignored data | not product bugs; the DB seam is `builder-38`'s batch | the orchestrator's M-1844 (04:31) | ENV / OPEN (`builder-38`) |

## 3. `no 'Madden NFL 27' window after 600s` — three causes, one string

This row is the one that costs the most, and the reason string cannot tell the three apart. Read
the run dir, not the reason:

1. **EA Desktop is stuck `criticalOffline`.** `EADesktop.exe` runs with **no window**, and the
   launch reaches it (`EALauncher.exe origin2://game/launch/…`) but the RTP hand-off never comes
   back: both helper events carry `"authenticated":false,"criticalOffline":true` and the helper
   times out after 20 s. MMC applied the pack cleanly, so nothing on the mod side is wrong.
   **Fix:** quit EA Desktop from the tray, reopen it, and confirm it is signed in and shows
   Madden 27 as launchable. The pilot then hands back with a read-only tail of EA's own logs
   (`launch_diagnosis`: `EALaunchHelper.log` / `EALauncher.log` / `EADesktop.log`), which is what
   names this cause — `2026-11-16_133244_boot-game` has **no frame at all**, because the pilot
   never saw a screen. Evidence: M-1783, M-1793, `a20e69a6`.
2. **MMC's elevated symlink step was never approved.** The manager stays alive on its own
   `Frosty Mod Manager` dialog, `ModData\<pack>` stays an empty skeleton, and the whole tree is
   waited on, so neither `--launch-timeout` nor `--launch-grace` can fire (they need the manager to
   exit). **Fix:** approve the elevation prompt, or run MMC as administrator and apply the pack
   yourself. Evidence: M-1838 (the 20-minute hang), and `--launch-stall` (`builder-34`) lands the
   cap that ends it in ~4 min with the elevation named. **That empty skeleton outlives the run:**
   the next apply then reports a false mod error or dies part-way, which is why
   `mmc-moddata-leftover` (the row above) is the same cause wearing three faces — delete the
   skeleton before retrying.
3. **The manager is still copying the pack.** A pack switch copies ~4.3 GB of `ModData` (~6 min),
   so no window yet is normal. **Fix:** wait; nothing is wrong.

The queued pilot **preflight** (M-1843) is what turns all three into a failure in seconds with a
one-line cause: EA present, signed in and not `criticalOffline`; no `MMCModManager.exe` left open;
the saves folder readable for the seat; no stale `.loaded_franchise.json`; the requested pack in
`manager_config.json`.

## 4. The other Windows-side note: `ModData` ACLs deny a seat user

Not a run signature, because it fails before a run dir exists: `MMCModManager.exe -launch` dies in
`FrostyModExecutor.DeleteSelectFiles` with `Access to the path '…\ModData\<pack>\Data\win32\…' is
denied` when `ModData` has no ACE for the user the pilot runs as (the game folder's grant is not
inheritable, and a `ModData` tree built from WSL is owned by `CREATOR OWNER`). **Fix**, from an
account that owns the folder:

```
icacls "C:\Program Files\EA Games\Madden NFL 27\ModData" /grant "<user>:(OI)(CI)M"
icacls "C:\Program Files\EA Games\Madden NFL 27\ModData" /remove:g "<user>"    # undo
```

Then let MMC rebuild the pack (`-launch` again). Evidence: M-1778 (`MuAgent` needed
`Jean-Rafael\MuAgent:(OI)(CI)M`), with the undo command it asked JR to keep.

## 5. Keeping this current

- A new signature appears in the table as `unclassified — investigate` and in `--check`'s exit
  code. Add its class to `tools/madden_failures.py` (`CLASSES`) and a row here with the same
  `Key`, or hand it to the docs builder.
- `tests/test_madden_failures.py` asserts that every class key the tool can print has a row here,
  so the two cannot drift apart.
- A row that **cannot** be a signature — a naming rule (`autosave-name-truncated`) or a pointer to an
  anchor another session owned (`manage-rosier-hub`, `profile-unavailable-title`, both satisfied by
  `f092828d`) — says so in its `Status`, and gets **no** `CLASSES` entry: nothing in `stop.json` or
  `handback.json` can carry it, so there is nothing for `--check` to flag. The tests assert that
  direction too, so a pointer row is never mistaken for a class (and a class never quietly loses its
  row).
- When a fix lands, change the row's `Status` to `FIXED (<sha>)` rather than deleting the row: the
  count going to zero is the evidence, and the symptom stays greppable.
