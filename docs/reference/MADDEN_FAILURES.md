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
| `unrecognised-screen` | `unrecognised screen for <count> looks` | 12 | Windows OCR reads a frame the catalog has no anchor for — a faded or scrolling row, an overlay, a presentation card — so every look is UNKNOWN | capture the frame, classify it, add a `catalog.json` entry (the spike flow, `MADDEN_PILOT.md` §8). **A frame whose words happen to match the load art can be another process's window covering the game** — `561e503e` names that case first as `covered-window` (EA's splash over Madden), so check for it before cataloguing a frame that reads `MADDEN_LOAD_ART` | `2026-11-16_140551_quit/steps/0021_UNKNOWN.png`; M-1793 (WEEK A), M-1801 (the primetime card) | FIXED (`3c5c11db`, `builder-37`, 2026-11-17): replaying all 8,944 saved looks leaves **9 of the 12 runs fully classified** and the 24 frames still UNKNOWN are loads and overlays, not screens — `TITLE_SCREEN` gained the `SPORTS / PRESS ANY BUTTON` reading (6 frames change class, no others) and `catalog["unknowns"]` names `MADDEN_LOAD_ART`, `SIM_ADVANCING`, `NEWS_LOAD`, `PREPARING_GAME`, `LAUNCHER_CONSOLE`, `PROBE_OVERLAY`, `MENU_FRAGMENT`, `OPENING_GRAPHICS`, `MAIN_MENU_OTHER_MODE`, `PRACTICE_TYPE`, `DESKTOP_WINDOW` and `BLANK_FRAME` in the stop (`unknown_signature`/`unknown_reason`) without ever classifying them; `MADDEN_PILOT.md` §3.1 is the table and `tests/test_madden_pilot_catalog_coverage.py` the proof |
| `driver-no-window` | `driver failed: no window matches <window>` | 8 | the game window is genuinely not there: never started, was closed, or crashed | no fix should hide it — there is nothing to press. Check `Madden27.exe` and the launch rows | `2026-11-13_160330_launch/steps/0004_ACCOUNT_ERROR.png` | BY DESIGN (an honest stop) |
| `driver-no-json` | `driver failed: win_agent printed no JSON` | 0 | the driver returned nothing and the reason carried no vsock marker — a different interop or driver death with the same shape | nothing to do yet: no run in the 2026-11-17 corpus reaches this row (the vsock row catches all 16 no-JSON stops), and it exists so a bare no-JSON failure is never swallowed by the vsock class | none in the corpus; the class is the fallback under `driver-vsock` | OPEN — no instance yet, kept so the class cannot hide |
| `driver-not-foreground` | `driver failed: <window> is not the foreground window after refocusing` | 8 | another window held the foreground — most often MMC's elevated `Frosty Mod Manager … (Madden NFL 27™)`, which `find_window` used to accept as the game | `find_window` keeps only `Madden27.exe`'s own window and the refocus retries (`beb31976`) | `2026-11-10_022348_sim-season` | FIXED (`beb31976`) — last seen 2026-11-10, before the fix |
| `launch-no-window` | `no <window> window after <seconds>` | 7 | **four causes behind one string** — see §3: EA Desktop stuck `criticalOffline`, **EA's session invalid** (the last `DesktopFSM[...]: state changed: X -> Y` is `awaitingAuthentication` and a `"code":100105` token failure follows it — the client sits on "Sign in to your EA Account"; `has-auth:[false]` is on every launch and is **not** the signal), MMC's elevated symlink step never approved (the manager alive on a modal), or the manager still copying a pack (~4.3 GB). A **leftover `EALaunchHelper.exe`** from the failed launch is the same failure's other half and is named separately (§3) | (a) restart EA from the tray and confirm the game is launchable — **if it shows "Sign in to your EA Account", sign in again (password/2FA)**: only that clears it; (b) approve the elevation or run MMC as administrator; (c) wait — the manager is working; (d) `kill --name EALaunchHelper.exe` for a helper left past its watchdog | `2026-11-16_133244_boot-game` (**no frame: the pilot never saw a screen**); `2026-11-18_1830_tier_t_retry_launch` (three launches, zero windows: the dead session); M-1783, M-1838, M-2011 | OPEN — `--launch-grace` names (a) with EA's own log tail (`a20e69a6`) and `--launch-stall` names (b) (`187c2e21`, `builder-34`), both on main; the EA client itself is JR's restart/sign-in. The preflight now **refuses the dead session in seconds** (`ea-session`, `builder-71`, M-2011) and **names a leftover helper** (`ea-helper`, same commit) — the client's own sign-in stays JR's |
| `load-stall` | `Stuck · the pre-menu frame has not changed for <seconds> (the load is not progressing)` — (`--load-stall`'s cap; the reason also names the screen and its signature, e.g. `UNKNOWN [MADDEN_LOAD_ART]`) | 3 | the pre-menu frame sat identical past `--load-stall` (120 s default). In **all three** instances the frame was **not a Madden load**: `EALaunchHelper.exe`'s full-screen `EA Splash Screen` covered the Madden window while EA Desktop was offline (`EC:10007`), and `look` grabs Madden's client rect, so OCR read the splash's own MADDEN 27 art and the frame was named `MADDEN_LOAD_ART`. Behind it the game was at `PRESS ANY BUTTON` every time | the cap itself is right and stays: a load that really is stuck must hand back long before `--launch-timeout`. The false read is fixed by `561e503e`'s cover probe, which names the covering window **first** (`covered-window` below). If a stop still reads `MADDEN_LOAD_ART` with no `cover` block, the load really is stuck — close the game (and a windowless EA Desktop) and launch again | `data/pilot_runs/tier-t-unblock-launch`, `-launch2`, `-launch3` (120 / 243 / 182 s); `data/pilot_runs/tier-t-unblock-frames/REPORT.md` FINDING 1; M-1905; `LOAD_STALL` and `_load_stall_stop` in `tools/madden_pilot/jobs.py` | FIXED (`561e503e`) for the false read — the three instances were EA's splash, not a load; the cap stays BY DESIGN |
| `covered-window` | `Stuck · a foreign window covers the game: <window> covers <share>% of Madden's client area` | 1 | another process's top-level window was drawn over Madden — EA's `EA Splash Screen` from `EALaunchHelper.exe`, 100% of the client rect, while EA Desktop was offline. `look` grabs Madden's client rect, so the frame's pixels are the other window's; before `561e503e` such a frame read as `MADDEN_LOAD_ART` (or, on a splash that OCRs as the title, as `TITLE_SCREEN`) — a **screen the pilot could press on** | `561e503e` (`navigate.covering_window` + `rect_covered`): the driver's own `windows` list is read topmost-first and the first visible foreign window of another process covering ≥ `COVER_MIN_FRACTION` (0.5) of Madden's client area is named; the frame is saved as `steps/NNNN_COVERED.png`, **never classified**, its picture never read for an unknown signature, and the stop names the window, its exe, the share and what to do (close the splash, or restart EA Desktop and sign in). The block rides `stop.json`, `handback.json` and `launch`'s `result.json` as `cover` | `data/pilot_runs/2026-11-17_222958_launch/steps/0001_COVERED.png` and `stop.json`; `data/pilot_runs/tier-t-unblock-frames/REPORT.md` FINDING 1 (the four earlier launches read `MADDEN_LOAD_ART`); M-1905, M-1914; `tests/test_madden_pilot_cover.py` | FIXED (`561e503e`) — first seen, and named, on the first launch after the fix. **OPEN defect (M-1917, the same evening):** a **click-through layered** overlay counts as a cover — NVIDIA's `NVIDIA GeForce Overlay DT` (`NVIDIA Overlay.exe`) is full-screen, transparent and input-disabled, sits above every window and relaunches within a second of being killed, so `covering_window` (no alpha/extended-style test) stops every changed or UNKNOWN frame on a box where it is up. Fix shape: skip a window whose exe is the overlay, or one whose extended style carries `WS_EX_TRANSPARENT`/`WS_EX_LAYERED`. **Root cause measured by JR (2026-11-18): EA Desktop was in offline mode.** With offline mode **on**, `EALaunchHelper.exe` opens its shared RTP splash (`Splash window started` / `createQmlView [LaunchHelper]`, the `rtp_shared_splash` gate) and never receives the launch-complete event — every helper telemetry line reads `authenticated:false, criticalOffline:true` — so the splash sits over Madden for the whole session. Turning offline mode **off** (client online) dismissed it and the game was visible. ~~**Keep EA online for automated runs**; offline mode is usable only if something else ... is proven first.~~ **That rule is history** (D38, JR 2026-11-19): offline mode is supported, the splash is dismissed by the kill in `MADDEN_PILOT.md` §5.4a once `Madden27.exe` exists, and the measured cause of the 2026-11-19 queue was an unanswered permissions dialog (M-2230). The preflight's `ea-offline-mode` row still reads EA's own **`"offline"`** telemetry field (last reading in a log written within 30 min, never `criticalOffline` alone, the helper's `rtp_shared_splash` gate measured true on online launches too) and now **reports it as `warn` instead of refusing** (`builder-87`); `launch --direct-exe` remains the opt-in route that skips the EA hand-off. See `MADDEN_PILOT.md` §5.7 |
| `mmc-moddata-leftover` | `MMC Mod Manager is alive but has made no progress for <seconds>` — and, behind it, one leftover tree that showed up as three different-looking failures: an elevation cancel, a **false mod error** on the *next* apply (`One or more errors occurred while attempting to load the following mod: Commanders EA Sign Removal Attachment Mod`, though every `.fbmod` parsed), and an NRE at 4.0 GB | — | the symlink script is run **elevated** and the elevation was not approved, so `FrostyModExecutor.RunSymbolicLinkProcess` reports `The operation was canceled by the user` and MMC leaves `ModData\<pack>` as an **empty skeleton** (`0 files, 0 links`); the leftover skeleton then makes the *next* apply lie or die part-way. The cause is the leftover tree, not the pack's content — the same pack minus ours is JR's working `Mu Base`. **A second, non-elevation cause (2026-11-24, build 3487916):** the manager's own **Update Profile SDK** window after a game patch — it writes nothing under `ModData` either, and the stall's text named the elevation instead (`MADDEN_FAILURES.md` §6 item 3, `data/pilot_runs/2026-11-24_193706_launch`). **Fixed `builder-104`:** the stall now reads the visible windows of MMC, EA Desktop and the anti-cheat launcher and names one it finds (*"MMC Mod Manager has a window open: 'Update Profile SDK' … a person is needed at the PC"*), with the guessed cause replaced by what was observed and `applied: null` on the receipt; the status stays `Stuck` and nothing is pressed outside Madden's window | tell a real apply from a skeleton by `ModData\<pack>`: a real one is ~**326 links / 60 files / 4.3 GB**, the same shape as `ModData\Mu Base`; an empty or partial skeleton is **deleted and the apply retried** (MMC rebuilds it on the next launch, `Mu Base` and `ModData\Mu Base` are never written). `--launch-stall` (240 s) ends the wait and names the elevation to approve — or the window MMC itself has open, in `launch_stall.dependency_windows` (`builder-104`) | `data/facescan/cohorts/buf_12/live_run_report.md` §6, §10 (attempts 1–4, the skeleton, the fix), M-1859; the 20-minute hang is M-1838 / `2026-11-17_032332_boot-game`; `LAUNCH_STALL` in `jobs.py` (`builder-34`) | OPEN — the cap is on main; **no run dir carries this signature yet** (the corpus' 8 `no window` hand-backs predate it), so a stop naming it is new, not a regression |
| `resume-game-prompt` | `no route from RESUME_GAME_PROMPT to FRANCHISE_LIST` — a `boot-game` hand-back whose `screen` is `RESUME_GAME_PROMPT`, `next` reading *choose RESUME to continue the game it left unfinished, or DELETE to discard it; the pilot presses neither* | 1 | the franchise's last game was left **unfinished**, so the load raises `Would you like to resume your Franchise game?` under `WARNING: If you do not resume your game, all progress will be lost.` with RESUME / DELETE. A `--to kickoff` run stops *inside* a game and is then killed, leaving `INGAME-RESUMEDATA` behind — every one of those runs can raise it on the next load | **it is a screen, not a defect.** No job presses either answer — the catalog keeps both labels `never_select` — so the hand-back names the dialog and **JR answers it by hand**. **JR's default answer is DELETE** (2026-11-29): a Mu run never loads into a game — it loads the save and advances from the hub — so the suspended game is never what the run wants, and DELETE discards the suspended game (`INGAME-RESUMEDATA`), **not a save**, so the regular load flow proceeds. The one exception is a dynamic-presentation debugging run, which may want the mid-game state; that stays JR's answer by hand too | run dir `2026-11-17_045353_boot-game` (`handback.json` 04:55:29, `steps/0006_RESUME_GAME_PROMPT.png`); `catalog.json`'s `RESUME_GAME_PROMPT` (`confirm_ok: []`, both labels `never_select`); live report §11 (JR pressed DELETE, `INGAME-RESUMEDATA` gone); M-1859 | BY DESIGN (a catalogued screen; the pilot hands back rather than guess) — the habit it teaches is that a `--to kickoff` run leaves the prompt behind, and JR clears it with DELETE |
| `week-header-unreadable` | `can't read the week header (2026. WEEK N) on the hub` (and `the hub has no week header and the week is unknown`, `can't read the week from the hub or the save`) | 6 | Windows OCR mangles the header digit (`WEEK 4` → `WEEK a`) or the hub carries no header at all | `header_band` reads the digit from the pixels instead of the OCR text (`ab9127f2`, `a9d7532f`); a bye week's hub is read from whichever tab the run opened on | `2026-11-13_audit-cp_L3c_kickoff/steps/0004_HUB_WEEKLY.png`; M-1790, M-1793 | FIXED for the mangled digit (`ab9127f2`); the no-header cases are the bye and offseason rows |
| `no-route` | `no route from <screen> to <screen>` | 5 | the catalog has no path between the two — e.g. `quit` from a live game (`GAME_PLAY_CALL` → `FRANCHISE_LIST`) is `watch-game`'s QUIT GAME route, not `quit`'s | leave a live game with `watch-game`, or back out to the hub first | `2026-11-14_074636_quit/steps/0002_GAME_PLAY_CALL.png` | OPEN — a route gap, not a crash; each pair needs its own route |
| `forbidden-quit-franchise` | `Forbidden · refusing to quit franchise (unknown)` | 4 | the safety guard: quitting writes `<save>-AUTOSAVE`, and the loaded franchise's class could not be read | close the game instead, or pass `--franchise TUNE-<tile>` only when it is true | `2026-11-13_041109_ingame-quit3`; `ce711031` | BY DESIGN (the guard) |
| `highlight-unreadable` | `Stuck · highlight on FRANCHISE_LIST is unreadable and '<save>' has no on-screen box; not pressing` (the generic `highlight on <screen> is unreadable and <label> has no on-screen box`) | 1 | neither the selected row nor the target label's own box was on the frame, so `highlight()` has nothing to compare and an arrow would be a blind press onto whatever the cursor sits on. On `FRANCHISE_LIST` that is a tile whose name OCRs wrong, or the faded first look after a cold boot | the guard is right and stops with no key pressed (`MADDEN_PILOT.md` §5). The route around it is the tile's own: `boot-game --park-saves` leaves one tile so the load cannot pick the wrong save, clones are named in letters only (no `0`/`O`, `1`/`I`), and a stale list rebuilds on the main-menu round trip — the same read that `tile-not-found` names one step later | `data/pilot_runs/2026-11-17_2235_buf27_verdict/steps/0039_FRANCHISE_LIST.png` (`tier-t-verdict`'s live pass, M-1917: `TUNE-BUF28` was on the list but its box did not read) | BY DESIGN (the guard) — a tile-read problem, not a missing press |
| `highlight-wrong-row` | `Stuck · highlight on PLAYER_CARD is 'GOALS', not 'EDIT PLAYER'; not confirming` (the generic `highlight on <screen> is '<read>', not '<label>'; not confirming`) | 1 | `confirm_on`'s read-back after the arrow walk: the border sat on a different row than the one the route names, so the guard refused instead of pressing Space. Measured 2026-11-17 on `PLAYER_CARD` in `tier-t-verdict`'s live pass: the card opened on its `GOALS` tab and the route's `EDIT PLAYER` highlight never reached the row (the walk read the wrong neighbour; the edit itself is refused by policy, so nothing was lost) | the guard is right and stops with no key pressed. The route fix is the card's own tab/row geometry on that frame — a follow-up for the `PLAYER_CARD` route, not a reason to press | `data/pilot_runs/2026-11-17_2235_tier_t_verdict/steps/0158_PLAYER_CARD.png` (M-1954 §5, `audit-h`; `tier-t-verdict`'s live pass) | **DIAGNOSED (`builder-61`, 2026-11-18)** — the frame is a **real player card**, not a transient one and not a missing anchor: `PLAYER_CARD` on its OVERVIEW tab, rail GOALS … EDIT PLAYER, `PLAYER PROFILE` and `CORE ATTRIBUTES` all readable, and `border_highlight` on its own pixels answers `GOALS` (the rail's first row is selected on arrival). The class was right all along; the walk is what cannot be credited, so the guard's refusal is the correct outcome and no window was lost. Pinned offline on `tests/fixtures/pilot_playeredit/player_card_goals_selected_0158` (+ PNG). **ROUTE FIXED OFFLINE (`builder-64`, 2026-11-18):** the rail's own grid is measured end to end (`131 + 91*k`, outline 95 px, eight cards; `tier-t-verdict` steps 0157-0167 pinned as `player_card_rail_row2_0161` … `rail_row8_0167`) and `Pilot.rail_walk` now walks GOALS → EDIT PLAYER as seven Downs, reading the outline back after **every** press and again in `confirm_on` before Space — the four saved looks 0157-0160 that sit on GOALS through presses that changed nothing are exactly why the walk counts rows, not keys. `border_highlight` cannot name three of the eight cards (their labels wrap onto two lines); the outline can. **Still OPEN as a live route:** no session has yet walked the card with this code on the box — the next capture pass is the live proof |
| `highlight-did-not-move` | `moving the highlight to <label> left <screen> for <screen>` | 4 | a press landed but the screen changed into one the route did not expect (READY → UNKNOWN, SIMULATE DRAFT → DRAFT_HUB) | the pilot stops rather than pressing again; the landing screen needs a catalog row or the route a new hop | `2026-11-12_210824_boot-game/steps/0054_UNKNOWN.png` | OPEN |
| `advance-week-highlight` | `moving the highlight to ADVANCE WEEK left HUB_GAMEDAY` | 4 | the confirm left the hub into `ADVANCE_MENU` or another tab and the landing read UNKNOWN — most often because the hub itself was misread (its tab row OCRs `ROSTER`) | the wildcard `*ROSTER*` tab-row anchor and per-tab hub words (`a3d5f0da`, M-1790) | `2026-11-10_043424_sim-season/steps/0025_UNKNOWN.png` | FIXED (`a3d5f0da`) — last seen 2026-11-10 |
| `advance-flyout-stuck` | `waited <seconds> for the end of FORCE ADVANCE, still on ADVANCE_MENU` (the same string with NEXT WEEK or READY TO ADVANCE) | 2 on PC-2 (2026-11-29, `2026-11-29_121524_advance` stop 1 at 12:15 and stop 11 at 23:18) | `ADVANCE_MENU`'s FORCE ADVANCE flyout stayed up under the confirming Space, so `jobs.wait_known` (`what=f"the end of {label}"`) waited out its whole budget on a menu that would not clear. `Pilot.wait_for` looked like the fix's home but has no caller, so a fix there reached nothing (audit-cp M-3112 F1) | **JR 2026-11-30, relayed in M-3116 ("choose option (b)")**: at the timeout `jobs.wait_known` spends **one Back** and looks again; `jobs._sim_one_week` then reads the week from the hub the Back reached — **same week** → retry the advance **once**; **next week** → carry on, never a second FORCE ADVANCE; **no hub, or the retry stalls** → hand back as before. One Back and one retry **per run**, not per stalled week (M-3137 L1: the stepped state carries the limit across calls). **2026-11-30 (`builder-110`, M-3137, audit-cp's FAIL on `1e40ed4f`):** only a distinct week is comparable (a regular-season `WEEK n` or a postseason round — a preseason week or an offseason stage reads `week: None`, so two of them hand back as "can't tell" instead of pressing a second FORCE ADVANCE, N1); an unreadable week before or after the Back, or a Back that lands off a weekly hub, also hands back (N2–N4); a `back_to` entry (`PRACTICE_TYPE` → `HUB_WEEKLY`) must be followed by a hub look (N4); and the recoveries ride `handback.json` and `step_state.json` (N5) | `data/pilot_runs/2026-11-29_121524_advance` (PC-2); the 12:15 stop's `save_sha256_after` is null and the next run started from the same sha, so no sim was running | **FIXED 2026-11-30** (`builder-109`, `M-3112`/`M-3116`): `back_recoveries` and `week_recoveries` on `result.json`, `back_recoveries` on `stop.json`; `tests/test_madden_pilot_back_recovery.py`. **Re-fixed 2026-11-30** (`builder-110`, `M-3137`): the N1–N5 items above; `tests/test_madden_pilot_back_recovery_repro.py`. **Re-fixed 2026-11-30** (`builder-111`, `M-3157`, audit-cp's FAIL on `2bac6a78` + `bbe60396`): a round counts only when the header line says it — a bare round word beside a year-less `WEEK n` is a news card, so a week-18 late sim into `WILDCARD WEEK` is no longer read as the same point (R2/(c)); **no fingerprint, or a stamp that cannot be read, is "can't tell" and hands back** (R3/(a), R4); the save and the hub are re-read over a short settle before a retry (R6); the stepped `sim-chunk week` passes the session save's own stamp (b); and the pending `back_to` hub plus both recoveries ride `step_state.json` / `handback.json` (L2, L3); `tests/test_repro_back_recovery_bbe6039.py` |
| `practice-type-stuck` | `PRACTICE_TYPE did not clear after 30s (its catalogued wait is 30s): the frame is still not a screen, so nothing was pressed [PRACTICE_TYPE: …]` | 1 on PC-2 (2027 week 3, 2026-11-30) | the week's `PRACTICE TYPE` chooser is a known-unknown with `policy: wait, max_s: 30`; no job presses it, so the wait ran out and handed back. Nothing in the catalog said what Back does there | **JR 2026-11-30, relayed in M-3115**: Back on `PRACTICE_TYPE` returns to the weekly hub, so the entry carries `back_on_timeout: true` (+ `back_to: HUB_WEEKLY`) and the timeout spends **one Back** through the ordinary `press`, with no nested look (a nested look spent both Backs at once — M-3112 F2). Refused while a confirming Space's block is up (F5); one per screen per run; the caller reads a hub before the week walk resumes | `data/pilot_runs/2026-11-30` (PC-2, the clean P5-02 run's 2027 week 3) | **FIXED 2026-11-30** (`builder-109`, `M-3112`/`M-3115`): `Pilot._back_recovery_allowed`/`back_recover`; `stop.json`/`result.json` carry `back_recoveries`; `tests/test_madden_pilot_back_recovery.py` |
| `tile-not-found` | `couldn't find the <save> tile in CURRENT FRANCHISES` | 3 | the tile name OCRs wrong (`TUNE-NF1` → `TUNE-NFI`, `TUNE-P4A` → `TUNE-UA`), or the list is stale (tiles for saves no longer on disk, a clone made while it was up) | name clones in **letters only** (no `0`/`O`, `1`/`I`); `boot-game --park-saves` leaves one tile to read (`MADDEN_PILOT.md` §5.1); the list rebuilds on the main-menu round trip | `2026-11-13_110927_sim-season/steps/0010_FRANCHISE_LIST.png` | **PARTLY FIXED 2026-11-21** (U3, `PILOT_SPEED_AND_UNKNOWNS_PLAN` §2.6): `fold_glyphs` folds the letter→digit pairs a tile name OCRs wrong on **both** sides of `label_match` (`I`→1, `O`→0, `S`→5, `B`→8, `Z`→2, `A`→4), so `TUNE-NFI` now matches `TUNE-NF1` and `TUNE-UA` matches `TUNE-U4`; `tests/test_madden_pilot_ocr_fold.py` pins both. **Not fixed: `TUNE-P4A` read as `TUNE-UA`** — that misread loses two characters (`P4`) and reads the survivor as `U`, which is not a glyph pair and cannot be expressed by one, so `label_match("TUNE-UA", "TUNE-P4A")` is provably false and a test asserts it; a glyph fold cannot recover text OCR never read, so for that name the letters-only naming rule and `--park-saves` remain the whole answer. **2026-11-29 (`builder-107`, M-3085):** a tile name that drops **one** glyph, or reads one glyph as its look-alike (`W`↔`V`), now matches through `jobs._tile_resolved` when **exactly one** save in the folder is one OCR slip away and no other save reads its own name on the same frame; the reading is recorded as `tile_aliases` on the receipt and `Pilot.tile_alias`/`ocr_label` make `confirm_on`'s read-back accept it, so the walk and the confirm agree on the tile. Two candidates, or a reading that is a save's own name, still refuse as before. Measured on `CAREER-TUNE-DSBV` read `TUNE-DSW` (2026-11-29, `d48-supersim-baseline-v3` steps 0060-0063; pinned by `tests/fixtures/pilot_franchise_list/`). A misread that loses **two** characters (`TUNE-P4A` → `TUNE-UA`) is still not resolvable; letters-only naming and `--park-saves` remain the whole answer there. **2026-11-30 (`builder-109`, M-3107, audit-c2's FAIL on `92dbd9bd`):** the one-slip rule is now a **misread** rule only. A reading that ends in `-`, is shorter than `TUNE-` plus three characters, or is a strict prefix of a save's name is a truncated tile name and never resolves; nor does a glyph missing at the end of the read. That closes three wrong-tile paths the first rule opened — a stale tile whose name is a prefix of a save (a stale `TUNE-DSB` with `TUNE-DSBV` in the folder) read as that save, a truncated autosave read (`TUNE-DSBT-`) as its base tile, a bare `TUNE-` as a short save. **2026-11-30 (`builder-110`, M-3133, audit-c1's PARTIAL on `b3ddac6d`):** only a glyph dropped **inside** the name is an accepted answer; a substitution or an added glyph that survives the digit and `W`→`V` folds stays a *candidate* (so two still refuse) but never resolves one, because a stale `TUNE-DSBX` with `TUNE-DSBV` in the folder — or `TUNE-NF2` with `TUNE-NF1` — is a different tile. **2026-11-30 (`builder-111`, M-3160 N-5, audit-c1's M-3151):** every one-slip fit is a candidate, the folded distance itself (`_ocr_slips(read, name) <= 1`), so a live save that matches only through the `W`→`V` fold or as an end-cut counts too and a neighbour one inner drop away can no longer resolve alone; the answer rule is unchanged (inner drop only). Two inherent limits remain, guarded only by the main-menu rebuild: a stale tile one inner drop from a save, and a stale tile genuinely named `TUNE-DSW`. `find_tile` uses the same proof, so the walk also reaches a short-read tile it did not start on (after a season the autosave sorts first), and the alias is CURRENT FRANCHISES-only and re-proved per walk. Not fixed: the stepped engine's own list load (`step_advance.py`, `Pilot.highlight`) |
| `autosave-name-truncated` | **no stop names it.** `result.json` shows `written: {"save": false, "autosave": false}` / `autosave_written: false` while the hub week did move, and the saves folder holds a `<save with its last characters cut>-AUTOSAVE` that is not `<save>-AUTOSAVE` | — | Madden truncates a long clone name when it writes the autosave: `CAREER-TUNE-PTUNE-FACES` (23 characters) wrote **`CAREER-TUNE-PTUNE-FACE-AUTOSAVE`** — 31 characters, `FACE` not `FACES` — so `<save>-AUTOSAVE` no longer pairs with the save, and everything that pairs them silently misses it: the autosave copy over the named save, `--park-saves` / `_sole_tile_load`'s `{save, save-AUTOSAVE}` allow-list, and the `written` block | name clones short. The measured cap is **31 characters for the autosave name**, i.e. `<save>` ≤ **22**; the live report's conservative rule is ≤ 20 (`CAREER-TUNE-BUFFACE` is 21). **Check:** after a run, the saves folder holds `<save>` and exactly `<save>-AUTOSAVE`, and `result.json`'s `written` block is not all-false | `data/facescan/cohorts/buf_12/live_run_report.md` §18 (the truncation, the naming rule) and §19 (the stray file deleted); `jobs.py` pairs `f"{save}-AUTOSAVE"` (`_park_saves`, `_sole_tile_load`, the `written` blocks) | OPEN — a naming rule, not a code defect; **no class**, because no stop or hand-back carries it, so there is no signature for `--check` to flag |
| `highlight-missing` | `couldn't highlight <label> on <screen>` | 3 | neither the selection nor the target label read on the frame, so `highlight()` stops instead of moving the cursor blind | nothing to fix in the guard: the screen needs its own anchor or `unreadable_selection` rule | `2026-11-12_231400_boot-game/steps/0051_GAME_PREGAME_READY.png` | BY DESIGN (the guard) |
| `goto-timeout` | `goto <screen> timed out on <screen>` | 3 | the target does not exist on that frame — on a bye week the Weekly Hub *is* `HUB_BYE`, so chasing `HUB_WEEKLY` ping-pongs; `HUB_OTHER` is not catalogued | the bye rule reads the week from whichever tab opened; `HUB_OTHER` is a coverage gap | `2026-11-12_202138_sim-season/steps/0062_HUB_BYE.png` | OPEN — the bye case is handled; `HUB_OTHER` is `builder-37`'s coverage |
| `idle-timeout` | `still on <screen> after <count> tries toward <target>` (a stop), a step hand-back `stall: two identical looks on <screen> changed nothing`, or `waited <seconds> for <what>, still on <screen>` | — | the **no-progress counters**: `navigate.Pilot.goto` adds one to `same` per look that returns the *same screen as the previous look* (reset to 0 the moment the screen changes, bounded by the catalog's `repeat` + `stuck_limit`); the step engine calls two identical looks a stall; and `framediff`'s 64-bit average hash with `CHANGED_THRESHOLD` = 6 bits is the cheap *has the picture changed?* test the loops use, so "same screen" and "same picture" answer the same question. A `waited` stop is the same question asked with a clock instead of a counter | **a real hang**: the same *readable* screen comes back look after look while presses have no effect — a swallowed press, a modal nobody can see, a lost foreground. **Not** a hang: a slow scene reads UNKNOWN, which does **not** increment `same` (`goto` sleeps, and Backs out after 4 in a row), and any real change resets the counter — so a load, an intro or a cutscene is waited out, not timed out. For a `waited` stop, check whether the `steps/*.png` were changing before re-running | `tools/madden_pilot/navigate.py` (`same`, `stuck_limit`), `step_advance._look_stalled` / `_stall_handback` (M-1349 MED-3), `framediff.CHANGED_THRESHOLD`; `data/pilot_runs/2026-11-19_splash_cycle1/steps/0069_MAIN_MENU_RAIL.png` and `…_splash_cycle3/steps/0073_MAIN_MENU_RAIL.png` | **FIXED** (`builder-87`, M-2246/M-2247) — **the first two instances (2026-11-19, `splash-live-proof`) were not hangs**: `launch` waited out its whole menu budget with the game sitting on a usable `MAIN_MENU_RAIL` main menu (OCR `SPORTS … ULTIMATE TEAM … PROFILE UNAVAILABLE`, frames changing by the second). Cause is the acceptance set, not the counter: `wait_menu`'s `MENU_SCREENS` (`tools/madden_pilot/jobs.py:120` at `c8377cbf`, which this row used to cite as `jobs.py:112`) **does** list `MAIN_MENU_RAIL`, as do `MAIN_MENU_SCREENS` (`jobs.py:4352` at the same commit), `navigate._CLEAR_LOADED_SCREENS` (line 36) and `step_advance.MENU_LANDINGS` (line 138), and `tests/test_madden_pilot_splash.py` launches onto it and asserts the run reports it instead of stopping. The counter itself is unchanged: a real hang on a readable screen is still a stop |
| `week-did-not-move` | `the header didn't move the week off <header>` | 3 | a swallowed press, or a phase whose header has no week number (`SUPER BOWL`, `PRO BOWL`) was treated as a week | read the stop from the save and stop as Stuck rather than re-press (`advance`'s stop naming, `MADDEN_PILOT.md` §5) | `2026-11-10_103511_sim-season/steps/0053_HUB_WEEKLY.png` | OPEN |
| `screen-wait-timeout` | `screen still unrecognised after <seconds> waiting for [<screens>]` | 3 | the same OCR gap as `unrecognised-screen`, inside a `wait_for`: the expected screen set never reads | the frame is saved before the stop — classify it and add the entry | `audit-visual-supersim-0806e87/steps/0072_UNKNOWN.png` (an audit's own run dir, no timestamp prefix) | OPEN — same fix path as `unrecognised-screen` |
| `manage-rosier-hub` | a hub look goes UNKNOWN while the tab row OCRs `MANAGE ROSIER`, so the run can stop as `unrecognised screen for <count> looks` or `screen still unrecognised after <seconds>` | — | the highlighted tab's own label is read as `MANAGE ROSIER` (the `T` as `I`), and the hub's tab-row anchor `*ROSTER*` does not cover it. The frame **is** a hub, so it is an anchor gap, not a new screen | **`f092828d` (`builder-39`)**: HUB_WEEKLY's tab-row anchor is the wildcard `*ROS*ER*`, which accepts `ROSIER`, `ROSTER`, `MANAGE ROSTER` and the glued `MANAGEROSTER`, and still demands the literal `ROS` and a final `ER` (so `PROSPECTS`, `CROSS` and a bare `ROS` do not match); replayed over all 8,332 saved looks it changes exactly that one frame (UNKNOWN to HUB_WEEKLY) and no other frame | `MADDEN_PILOT.md` §3.1 (the 38 residuals); M-1863 §3, M-1865; 2 frames in builder-37's 8,944-look replay; `tools/madden_pilot/catalog.json` (`HUB_WEEKLY`'s `line_is`) | FIXED (`f092828d`, `builder-39`) — the frame classifies as a hub; still no class, because nothing in `stop.json` or `handback.json` carries it |
| `profile-unavailable-title` | the title goes UNKNOWN when Windows OCR reads only its `PROFILE UNAVAILABLE` footer and none of `PRESS ANY BUTTON` | — | the same words are drawn on other frames, so a reading keyed on the footer alone would claim hubs as well as the title | **`f092828d` (`builder-39`)** settled it the safe way: these frames are the boot **load art**, not the title, so they gained the `EA_PROFILE_LOAD` **unknown signature** (`catalog["unknowns"]`) — named in a stop (`[EA_PROFILE_LOAD: …]`) and never classified, so no key can ever be pressed on one; the title itself still needs `PRESS ANY BUTTON` or the clean whole `MADDEN` word, and `quit`'s `confirm_needs` already accepts `PROFILE UNAVAILABLE` there | `MADDEN_PILOT.md` §3.1; M-1863 §3 (*a reading would also claim hubs*), M-1865; `tools/madden_pilot/catalog.json` (`unknowns.EA_PROFILE_LOAD`) | FIXED (`f092828d`, `builder-39`) — three `PROFILE UNAVAILABLE` load frames gained the signature in the corpus replay and no other frame changed class; still no class, because a load is named, never classified |
| `next-week-did-not-move` | `NEXT WEEK didn't move the header off <header>` | 2 | as `week-did-not-move`, on the `ADVANCE_MENU` confirm | as `week-did-not-move` | `2026-11-10_023615_sim-season/steps/0015_HUB_WEEKLY.png` | OPEN |
| `franchise-phase-not-week` | `boot-game: the franchise is not at a regular-season game week` | 2 | correct for a playoff or offseason save (`WILDCARD`, `STAFF WEEK`) — and also what a mangled `WEEK a` looked like | `ab9127f2` reads the digit from pixels; the hand-back for a phase save is designed | `2026-11-16_135843_boot-game/steps/0022_HUB_WEEKLY.png`; M-1793 | FIXED for the digit (`ab9127f2`); the phase hand-back is BY DESIGN |
| `advance-week-missing` | `couldn't highlight ADVANCE WEEK on HUB_GAMEDAY` | 2 | the selection border is not read on the hub (a light panel merging with the row), so the guard refuses | no fix yet; needs the hub's own frame | `2026-11-10_130335_advance/steps/0045_HUB_GAMEDAY.png` | OPEN |
| `driver-no-windows-python` | `driver failed: Windows Python not found (MU_WIN_PYTHON)` | 3 | the MuPilot venv (`C:\Madden27Modding\MuPilot\venv`) is missing — a rebuilt machine or a different drive | install `tools/madden_pilot/requirements-win.txt` into that venv, or set `MU_WIN_PYTHON` | `2026-11-14_074545_quit` | ENV — nothing can be driven without it; the message names the path |
| `refused-mmc-missing` | `couldn't start Madden with the MMC Mod Manager (path not found)` | 2 | the manager folder was not on disk — MMC reinstalled under a different version folder | point `MMC_MOD_MANAGER_EXE`/`MMC_MANAGER_DIR` at the current folder; the job runs the manager from its own folder (`3ef55a16`) | `2026-11-14_071936_boot-game` | FIXED (path/version); the refusal itself is BY DESIGN |
| `refused-ea-critical-offline` | `refused · EA Desktop is running with no main window and its own log says criticalOffline` | 1 in the corpus (`2026-11-17_222854_launch`), plus the same state live on 2026-11-19 | EA Desktop is signed in, has **no main window**, and the newest `EADesktop.log` tail says `criticalOffline: true` — M-1783's client. Before the preflight this cost the full `no window after 600s` (§3 cause 1), so the preflight (builder-41, `1f0fcb33`) refused it in seconds | **`builder-91` (D38, M-2282): the state is a warning, not a refusal.** The `ea-client` row records `warn` with the process, window, `critical_offline` and log file and lets the launch proceed (`1f0fcb33` read the same three facts), and the launch's own splash rule and window wait decide the outcome; a *genuinely* broken state still refuses (`ea-session`'s dead refresh token, `pack`, `saves`, the post-clear helper), and `--no-preflight` is no longer the only way to run an offline session | `data/pilot_runs/2026-11-17_222854_launch/result.json` (`preflight.checks[ea-client]`: `critical_offline: true`, 0.05 min), then `data/pilot_runs/2026-11-19_230214_launch/result.json` (refused) against `…_230302_launch` (`--no-preflight`, `MAIN_MENU_RAIL`, 1.37 min); M-1783, M-1905, M-1917 (0.85 min), M-2282; `tests/test_madden_pilot_preflight.py` runs the real preflight and the launch proceeds | FIXED (`builder-91`, 2026-11-20) — retired as a refusal, now a `warn` on the receipt: the same windowless `criticalOffline` state launched to `MAIN_MENU_RAIL` in **1.37 min** eighty seconds after `230214_launch` was refused (M-1917: 0.85 min), and under D38 offline mode is supported. The class stays in `tools/madden_failures.py` so old receipts still classify; it is never emitted again, and this row is kept for that corpus entry |
| `refused-ea-session` | `refused · EA Desktop is not signed in` — its own last `DesktopFSM[...]: state changed: X -> awaitingAuthentication` with a `"code":100105` token failure after it | 0 in the corpus (three launches hit it live on 2026-11-18, but they were not pilot runs) | EA's refresh token is dead: the client is running, has a main window and says `offline: false`, and still refuses every hand-off — its FSM sits on `awaitingAuthentication` while `Access Token response failed … "refresh_token is invalid","code":100105` repeats every 30 minutes — with the window on "Sign in to your EA Account". The `has-auth:[false]` line beside each `GameLaunch` is **not** evidence: every launch writes it, signed in or not (audit-c1 F1 on `4739eadd`, M-2051/M-2064), and it twice refused a healthy client | open EA Desktop and sign in again (password/2FA): no pilot action clears it, and restarting the client does not (measured) | M-2011; `2026-11-18_1830_tier_t_retry_launch` and two more (zero windows, no Madden) | FIXED (`ea-session`, `builder-71`, 2026-11-18) — the preflight refuses it in seconds instead of a 120 s launch each time; **rule corrected** (`155ecbb7`, `builder-74`, 2026-11-19): the FSM state plus the later `100105`, never `has-auth` |
| `refused-ea-helper` | `refused · a leftover EALaunchHelper.exe is still running while Madden is not` | 0 in the corpus (2 helpers were left behind over 3 launches on 2026-11-18) | a hand-off that never completed: the helper waits its own 60 s watchdog for a launch-complete event that never comes and stays running with nothing to launch. `mod-manager` looks for MMC only, so it was invisible and launches piled up | **`builder-87` (D38, audit-10 F3):** reported, not refused — the launch's pre-launch clear ends it *after* every other refusal has passed, and a helper the clear cannot end (an elevated one) is refused there, before the start, which is the one case the operator acts on. Under the old build `kill --name EALaunchHelper.exe` was the offered fix | M-2011; `2026-11-18_1830_tier_t_retry_launch`; `tests/test_madden_pilot_splash.py` | FIXED (`ea-helper`, `builder-71`, 2026-11-18) — then **moved to an allowance** (`builder-87`, 2026-11-19): the refusal a stale helper still produces is the post-clear one, and it names the helper |
| `refused-ea-client` | `refused · EA Desktop (EADesktop.exe) is not running: the Mod Manager hands the launch to it …` | 1 in the corpus (`2026-11-19_splash_cycle2`), plus the same state live in every loop after a splash dismissal | the splash dismissal kills `EADesktop.exe`; the very next launch found no app and the preflight refused in 4 s, so the rule that fixed the splash made the next launch impossible without a manual reopen | **`builder-87` under D38 (JR 2026-11-19): the row reports `warn` and lets the launch proceed** — an app this rule killed is expected, and MMC's own hand-off restarts it (measured 21:02:01, `EALaunchHelper` 44728 → `EADesktop` 9840, `data/pilot_runs/2026-11-19_splash_cycle3/`). The window wait's `launch_diagnosis` names a hand-off that still fails | M-2238 F2 (predicted), M-2246 (measured live), M-2247 (its addendum); `tests/test_madden_pilot_jobs.py` runs the real preflight with the app absent | FIXED (`builder-87`, 2026-11-19) — an allowance, not a refusal; the preflight test that used to pass only because every splash test ran `preflight=False` now runs the real path |
| `refused-ea-offline-mode` | `refused · EA Desktop is in offline mode (… states offline mode …)` | 2 in the corpus (2026-11-18 19:10 and 2026-11-19 20:54) | the client was put into offline mode by hand (the 2026-11-19 instance was JR's `manual_offline_forced_by_user` at 20:48:37), and the preflight refused it because offline mode used to be blamed for the shared-RTP splash | **D38 (JR 2026-11-19): offline mode is supported** — the row reports the state (`warn`) and the launch proceeds; the splash is dismissed once `Madden27.exe` exists, whichever mode the client is in. The measured cause of the 2026-11-19 queue was an unanswered `This game requires permissions` dialog, not offline mode (M-2230) | `2026-11-18_1910_tier_t_retry_launch5`, `2026-11-19_splash_cycle1_preflight_refused`; D38 in `OPEN_DECISIONS.md`; `builder-87`'s preflight test | FIXED (`builder-87`, 2026-11-19) — an allowance; the row stays for the two old receipts |
| `launch-manager-exited` | `Stuck · MMC Mod Manager exited <seconds> ago and no <window> window appeared` | 15 in the corpus (the most common launch failure) | the manager applied the pack and handed the launch to EA Desktop, then exited with no Madden window — so EA dropped the hand-off. Before the cap this spent the rest of `--launch-timeout` on a window that could not come | the stop itself names EA Desktop and its launch helper, and folds in EA's own log tail (`launch_diagnosis`). Check the client (signed in? a permissions dialog?) then retry; `--launch-grace` is the budget after the manager's exit | M-1783; `2026-11-19_050755_mod_update_fix_FM21`; `jobs._wait_window`'s `seen_running`/`gone_since` | BY DESIGN (the early hand-back, `builder-45`, M-1783) — classified here so a healthy corpus reads clean |
| `forbidden-title-prompt-missing` | `Forbidden · TITLE_SCREEN does not carry its own prompt (PRESS ANY BUTTON / PRESS BUTTON / PROFILE UNAVAILABLE)` | 2 in the corpus | a logo-only title frame: the prompt had not drawn, and the guard refuses to press Space blind, because the same frame can be a load with a saved franchise behind it | wait a second and look again, or launch again; `quit` holds the boot screen over `BOOT_HOLD_LOOKS` looks for exactly this. No new press is the fix | audit-11 LV2 finding 1; `2026-11-18_215926_mod_update_fix_AA/steps/0001_TITLE_SCREEN.png`; `jobs.quit_franchise`'s `confirm_needs` | BY DESIGN (the guard) — classified here for the corpus |
| `refused-pack-not-applied` | `refused · the pack MMC has applied is '<A>', not '<B>'` | 1 in the corpus | the direct route (`--direct-exe`) found `datapath.old` naming another pack, so starting the exe would load whatever MMC applied last instead of the pack asked for | apply the requested pack through MMC once (`launch --pack <B>` applies and starts it), then start with `--direct-exe`. Never edit `datapath.old` by hand | audit-codex P1, M-1995; `2026-11-18_1839_tier_t_retry_direct`; `jobs.direct_exe_refusal` | BY DESIGN (the apply proof) — classified here for the corpus |
| `refused-mmc-open` | `MMCModManager.exe is already open` | 1 | a second `start` only focuses the open manager, so the pack is never applied — and two managers race over `ModData` | close MMC first; the refusal is the fix (`3ef55a16`). This instance was `tier-t-live-3`'s hung manager (M-1838) | `2026-11-16_082646_boot-game`; M-1841 | BY DESIGN (a refusal) |
| `refused-watch-save-running` | `pipeline.watch_save is running` | 1 | a `CAREER-TUNE-*` clone keeps the real franchise's LeagueID, so the watcher would ingest it | stop the watcher for a pilot run | `2026-11-12_200716_sim-season` | BY DESIGN (a guard) |
| `refused-save-missing` | `no save <save> in the saves folder` | 1 | the save is not on that seat's disk, or `MADDEN_SAVES_DIR` names another folder | check `MADDEN_SAVES_DIR` and the seat (Seat 2 is tabled, M-1781) | `2026-11-14_065333_clone-save` | BY DESIGN (a refusal) |
| `refused-not-tune-save` | `only CAREER-TUNE-* saves are booted into` | 1 | an absolute path was passed where a save *name* belongs | pass `--save CAREER-TUNE-<name>`, never a path | `2026-11-14_092055_boot-game` | BY DESIGN (a refusal) |
| `refused-bad-to` | `--to must be kickoff or halftime or supersim` | 1 | a misspelled `--to` (`supersim-menu`) | `--to supersim` | `2026-11-12_162829_watch-game_dry-run` | BY DESIGN (an argument check) |
| `refused-changed-save` | `CAREER-TUNE-<name> changed since its last recorded run … sha256 <previous> -> <now>` | 0 in the corpus (the guard is new, 2026-11-19) | the clone no longer hashes to what the last run left: something other than a pilot run wrote it — a second session on the same clone, a hand copy, a killed Madden, a re-clone behind someone's back. The record is `data/pilot_runs/.save_shas.json` (`MU_PILOT_SAVE_SHAS` overrides); the clone's `-AUTOSAVE` pair is **not** the guard, because every advance rewrites it | check who wrote it (the message names the last run's dir, time and status), then either `clone-save` a fresh clone or pass `--allow-changed-save`, which runs anyway and records `save_sha.allowed: true` with the run that left the change | `MADDEN_PILOT.md` §5.9; `tests/test_madden_pilot_save_sha.py`; JR's ruling M-2113 decision 7, `builder-79` | BY DESIGN (the guard) |
| `refused-registry-unreadable` | `<save>: the clone-sha registry cannot be read (<path>: not valid JSON / not a JSON object / sha256 is not a sha256 hex digest)` | 0 in the corpus (the fail-closed rule is new, 2026-11-19) | the record file `data/pilot_runs/.save_shas.json` exists but cannot be read as a registry — truncated by a killed writer, hand-edited, or the wrong file behind `MU_PILOT_SAVE_SHAS`. It is refused rather than read as empty, because empty makes every clone `first` and the next write would replace every other clone's entry (audit-c1 M-2160 F3) | read the file: a truncated record is repaired by deleting it (every clone then reads `first`, which is safe) or by restoring the entries from the message's last-run fields; never edit it by hand while runs are live — a writer holds `.save_shas.json.lock` around its read-merge-replace. Point `MU_PILOT_SAVE_SHAS` at a per-clone file if you want a smaller blast radius | `MADDEN_PILOT.md` §5.9; `tests/test_madden_pilot_save_sha.py`; `builder-84`, JR's D36 | BY DESIGN (fail closed) |
| `forbidden-space-title-screen` | `Forbidden · Space on TITLE_SCREEN outside confirm_on` | 1 | the title screen's own prompt was not on the frame, so the press was refused | the `confirm_needs` rule (`PRESS ANY BUTTON` / `PROFILE UNAVAILABLE`) — a logo-only frame gets no key | `2026-11-10_013418_sim-season/steps/0001_TITLE_SCREEN.png` | BY DESIGN (the guard) |
| `forbidden-not-allowed-confirm` | `Forbidden · 'CONTRACTS' isn't an allowed confirm on HUB_ROSTER` (the generic `'<label>' isn't an allowed confirm on <screen>`) | 1 | the press named a row the screen's `confirm_ok` does not allow: on `HUB_ROSTER` only `INJURY REPORT` (and since builder-44 the unreadable `ROSTER` row, by geometry) may be confirmed, while `ADJUST LINEUP`, `CONTRACTS`, `DEPTH CHART`, `TEAM SALARY` and the rest open edit, trade or contract surfaces. The refusal is the guard working — a walk planned or hand-pressed a row the catalog refuses | **the safe next step is to open the list you actually wanted:** `ROSTER` opens the team's full roster list (`ROSTER_LIST`, the only route to a healthy player — Batch A), which is confirmed by the selection rectangle between `ADJUST LINEUP` and `CONTRACTS`, never by its own label; `INJURY REPORT` opens the injury list. `CONTRACTS` and `DEPTH CHART` stay refused (a contract surface and an editor), so a session that needs one of them needs a measured route of its own, not a press | `2026-11-17_playeredit_list/steps/0001_HUB_ROSTER.png` (tier-t-capture's route walk, M-1892); `MADDEN_PILOT.md` §3 `ROSTER_LIST` and §4's roster route; `builder-44` | BY DESIGN (the guard) — the row names a missing route, never a missing press |
| `forbidden-space-other-screen` | `Forbidden · Space on ACCOUNT_ERROR outside confirm_on` (the generic `Space on <screen> outside confirm_on`) | 1 | `ACCOUNT_ERROR` is MMC's own warning modal; its only exit is the focused **OK**, which has no allow-listed label, so `confirm_ok` is empty and `pilot.press` / `step-do key` refuse Space. A **stepped** cold boot therefore had no way past it: its own `next` list offered only `look`/`finish` | `561e503e` adds `dismiss` as a step action, whose allow-list is **the catalog's own `dismiss` exits** (never a screen name in the engine); a screen without one is refused and presses nothing. Space outside `confirm_on` stays refused everywhere, which is the guard working | `data/pilot_runs/tier-t-unblock-dismiss/stop.json` + `steps/0001_ACCOUNT_ERROR.png` (the refused first attempt; M-1905 used `pilot.dismiss` by hand and it worked); M-1905, M-1914; `tests/test_madden_pilot_step_advance.py` | FIXED (`561e503e`) for the engine gap — the refusal itself stays BY DESIGN |
| `confirm-on-wrong-screen` | `confirm_on expected <screen>, on <screen>` | 1 | the confirm found its label on a screen it should not be on — a stale look | every confirm re-reads its frame first; this one was not reproduced | `2026-11-10_042440_sim-season/steps/0009_HUB_GAMEDAY.png` | OPEN — one instance |
| `advance-menu-selection` | `couldn't highlight FORCE ADVANCE on ADVANCE_MENU` (and `highlight on ADVANCE_MENU is 'READY TO ADVANCE', not 'FORCE ADVANCE'`) | 2 | an all-user league cannot use READY TO ADVANCE, and its unread border reads the same as FORCE ADVANCE's, so Space closed the menu without moving the week | pin the selection by position: three Ups clamp on the top item, then one Down (measured rule, `MADDEN_PILOT.md` §5) | `2026-11-10_023000_sim-season`, `2026-11-10_023524_sim-season` | FIXED (the position pin) — last seen 2026-11-10 |
| `in-game-escape-no-pause` | `watch-game: Escape didn't reach the pause menu (QUIT_GAME_CONFIRM)` | 1 | a live play cannot be paused; the job bounds its Escapes and stops rather than pressing again | pause only between plays, and wait for the dead ball first | `2026-11-13_041208_ingame-quit1/steps/0007_QUIT_GAME_CONFIRM.png` | BY DESIGN (bounded) |
| `driver-elevated-window` | `driver failed: refusing window <window>: elevated=True` | 1 | the first window match was MMC's **elevated** `Frosty Mod Manager … (Madden NFL 27™)`, not the game | `find_window` keeps only `Madden27.exe`'s window and drops an elevated other-program match (`beb31976`) | `2026-11-13_145404_launch` | FIXED (`beb31976`) — last seen 2026-11-13, before the fix |
| `driver-mouse-corner` | `driver failed: abort: mouse is in the top-left screen corner` | 1 | JR's abort gesture: the mouse was parked in the top-left corner | move the mouse off the corner before a run | `2026-11-10_020350_quit` | BY DESIGN (the abort gesture) |
| `test-env-only` | not a pilot signature — the offline suite's known environment failures | — | `tests/test_weekly_capture.py::RunTest` still reaches a real database (the live-DB guard fires in every `-m "not integration"` run), and the teleport/snapshot tests need git-ignored data | not product bugs; the DB seam is `builder-38`'s batch | the orchestrator's M-1844 (04:31) | ENV / OPEN (`builder-38`) |

## 3. `no 'Madden NFL 27' window after 600s` — four causes, one string

This row is the one that costs the most, and the reason string cannot tell the four apart. Read
the run dir, not the reason. **A fifth cause, and the one measured on 2026-11-20/21:** the game
*did* start and then vanished at a franchise load, leaving a dump in `CrashDumps` and no window
— that is `M27_Unlockedv84B.fbmod`, §8, and no launch retry fixes it.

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
4. **EA's session is invalid.** The client passes every earlier check — it is running, it has a
   main window, and its own log says `offline: false` — and it still cannot hand a launch over,
   because its **refresh token is dead**: `EADesktop.log` moves its FSM to
   `DesktopFSM[awaitingAuthentication]: state changed: tempOffline -> awaitingAuthentication` and
   then repeats
   `Access Token response failed with statusCode [400] … "refresh_token is invalid","code":100105`
   every 30 minutes, and the window sits on **"Sign in to your EA Account"**. Those two lines are
   the reading: the **last** `DesktopFSM[...]: state changed: X -> Y` in the whole file, and a
   `"code":100105` line after it. The `has-auth:[false]` that rides every `GameLaunch` is not
   evidence of anything — every launch writes it, signed in or not (audit-c1 F1 on `4739eadd`,
   M-2051/M-2064). MMC exits cleanly,
   `EALaunchHelper.exe` waits out its own 60 s watchdog, and no window ever appears. **Fix: open EA
   Desktop and sign in again (password/2FA)** — nothing a pilot can do clears it, and restarting
   the client does not either (measured 2026-11-18: a restart came back signed-in-looking and still
   refused). Evidence: M-2011, three launches
   (`2026-11-18_1830_tier_t_retry_launch` and two more) with zero windows. The preflight's
   **`ea-session`** row reads those two lines and refuses in seconds with the fix named
   (`155ecbb7`, `builder-74`, 2026-11-19).
5. **A leftover `EALaunchHelper.exe`** from a failed hand-off is still running. It is not a cause of
   the missing window but the same failure's other half: the helper waits its own 60 s watchdog for
   a launch-complete event that never comes and is left behind with nothing to launch, and two
   accumulated in three launches. Nothing looked for it (`mod-manager` looks for MMC only), so
   failed launches piled up unseen. **Fix:** `kill --name EALaunchHelper.exe` (now on the driver's
   allow-list), then launch again. The preflight's **`ea-helper`** row names it (a warning, not a
   refusal) and the launch's pre-launch clear ends it; only an elevated helper the clear cannot end
   refuses. Evidence: M-2011.

The queued pilot **preflight** (M-1843) is what turns all of these into a failure in seconds with a
one-line cause: EA present, **signed in** and not `criticalOffline` (offline mode itself is a
supported environment under D38 and is reported, never refused; a missing `EADesktop.exe` is a
warning because MMC's hand-off restarts it); a leftover launch helper is reported and the pre-launch
clear ends it; no `MMCModManager.exe` left open; the saves folder readable for the seat;
no stale `.loaded_franchise.json`; the requested pack in `manager_config.json`.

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

## 6. After a game update: the pre-run pack check

Not a run signature: it surfaces as MMC's own dialog, a `launch-no-window` hand-back, or a game
that dies 25–35 s into the boot. **Measured 2026-11-18** (`mod-update-fix`, M-2056 and on; run
dirs `data/pilot_runs/2026-11-18_*_mod_update_fix_*` and `2026-11-19_044137_mod_update_fix_PROOF4`):
EA updated Madden mid-session (`Madden27.exe` 19:36, `v-1.0.141.28472`, game build **3468304 →
3487906**). Every modded launch stopped, in three ways:

1. **The apply fails.** *"One or more errors occurred while attempting to load the following mod:
   X … ensure that this mod is up to date"*. Seen for the roster mod, FranchiseMod1.3, Mu_FranchiseOnly,
   Rams_Chargers (named once; that one is a parallel-load race) and Mu_Buf12. The cause is legacy-file mods
   whose collector chunk id the patch changed (`MOD_BUILDING.md` §8). A pre-update cache can hide this
   for one apply: a 19:38 apply worked because MMC still held its old `madden27.cache`, and it was rebuilt at 19:47.
2. **The apply succeeds and the game crashes or hangs.** Bengals EA Sign Removal and More Gameday
   Cutscenes each crashed alone (Frostbite `CrashDumps` burst, EA `game.sess.exit … sdur` ~27–33 s).
   Seahawks Stadium Attachment alone hung on the pre-menu `Loading...` window. Stadium
   Experience 2.3 and Vikings EA Sign Removal replace assets that are gone in the new build.
3. **Noise that is not the update:** `The given key was not present in the dictionary` and an NRE
   both came from a leftover `ModData\Mu Test` (deleting it cleared them, the `mmc-moddata-leftover` row);
   *"The operation was canceled by the user"* is an **unanswered UAC prompt**: a fresh `ModData\<pack>`
   tree needs MMC's elevated symlink step, and it failed every time no one was at the PC; and one
   clean self-exit at 25 s did not repeat (M-2032 §4's intermittent close).

**How the update arrived.** EA Desktop's log shows `GamesManagerProxy::initiateUpdateV3 …
slug[madden-27-base-game]` at 23:59Z, 00:02Z and 00:25Z (just after a client restart and the
re-sign-in), then `installedStatus=[Installed]` at 00:37Z. **Automatic updates were already off**
(JR, 2026-11-19), so this was EA requiring the update once the client came back online and signed in.
It cannot be deferred: the update arrives when the client next signs in. **The old claim that EA's
offline mode avoids it is history** (D38, JR 2026-11-19): offline mode is supported, and the splash
`EALaunchHelper.exe` opens is dismissed once `Madden27.exe` exists (`covered-window`, §3). So a game
update can land at any online sign-in, and the check below is the only defence.

**The check, before any long run (about 30 s, plus one apply):**

1. **Game version marker.** Compare `Madden27.exe`'s mtime and the latest `game_installed_version`
   in `EADesktop.log` (`game.sess.exit` / `title_close`) with the last good pair: **2026-11-24
   18:56 / `v-1.0.141.28472`, game build 3487916** (`MmcHarness.exe info` → `game_build`); the pair
   it replaces is 2026-11-18 19:36:02 / same version, build 3487906. **The version string does not
   move with the build** — `v-1.0.141.28472` is identical across 3487906 → 3487916 — so only the
   harness's `file system head` says a second patch landed, and the mtime and `initiateUpdateV3 …
   installedStatus=[Installed]` (23:55:10Z → 23:56:12Z on 2026-11-24) confirm it. That update also
   arrived from the **already-running, signed-in** client with no sign-in of JR's, so "the update
   comes when the client next signs in" is too narrow (`MOD_INSTALL.md` §4).
   If either changed, the pack is unproven. Stop and run step 2 before the run. **The mtime is only a
   hint:** on 2026-11-19 it moved to 22:31:00 while the build did not change at all (EA's anti-cheat
   launcher touches the exe as it starts — `game_installed_version` stayed `v-1.0.141.28472` and
   `MmcHarness.exe info` still read `file system head=3487906`, `franchise-mod-2.2`), so read the
   harness's `head=` as the build and treat a bare mtime move as a touch, not an update.
2. **Re-apply and read MMC.** `launch --pack "<pack>"`. Then a new `crashlog.txt` in the MMC
   manager folder names a refused mod; a crash-dump burst under
   `Documents\Madden NFL 27\CrashDumps` with no window means a content crash; a run that reaches
   `FRANCHISE_LANDING` and stays up past 90 s is the pass. Someone must be at the PC for the UAC
   prompt whenever `ModData\<pack>` was deleted or never built.
3. **MMC will not apply anything until its own SDK is updated, and it says so in its own window.**
   Measured 2026-11-24 on 3487916 (`new-build-recovery`): the first `-launch` after the patch opened
   **Update Profile SDK** — *"The SDK for profile 'Madden NFL 27T' is out of date … Please launch the
   game via EA app or Origin, then click Next to begin the process of updating the SDK"* — and wrote
   nothing under `ModData`, so the pilot's `--launch-stall` stopped it as `mmc-moddata-leftover`
   naming the elevated symlink step, which is **not** what it was waiting on
   (`data/pilot_runs/2026-11-24_193706_launch`: `launch_stall.windows: []`, and the window is MMC's
   own WPF `HwndWrapper`). **The message is fixed** (`builder-104`): the stall now reads the
   unfiltered window list for `MMCModManager.exe`, `EADesktop.exe` and
   `EAAntiCheat.GameServiceLauncher.exe` on the stop, names a titled window it finds with the
   process that owns it, says a person is needed and nothing was pressed, replaces the guessed
   elevation cause with what was observed, and records `launch_stall.dependency_windows` plus
   `applied: null` on the receipt — the same `Stuck` status, so no caller retries or presses.
   Two handed steps clear it: launch Madden **once vanilla** through EA
   Desktop (`ModData` holds only `Default` then, so nothing of ours is loaded), then click **Next**
   in MMC's window. The harness is not affected: `MmcHarness info` reads the new head itself and
   reports `cache_build` = `game_build` = 3487916 even while MMC's own `madden27.cache` still says
   3487906; its first call after the patch costs **3 min 58 s** (patch processing + a full reindex,
   then 13 s a call), so a 120 s "timeout" there is the cache rebuild, not a hang.
   **Clearing it, and the wall behind it (both measured 2026-11-24).** JR launched the game once
   vanilla and clicked Next at 19:57 — `TmpProfiles/MADDEN27SDK.dll` (25,131,008 B) appears and the
   manager's own cache is rebuilt at 20:06. The **next** wall is MMC's elevated symlink step: the
   pilot starts the manager with an unelevated `cmd.exe /c start`, so the UAC prompt cannot be
   approved for it, and `crashlog.txt` reads `The operation was canceled by the user` in
   `FrostyModExecutor.RunSymbolicLinkProcess` — twice, at 20:08 and 20:20, each leaving
   `ModData\<pack>` a skeleton (delete it before retrying). **The route that needs no click is JR's
   Task Scheduler task `\Mu Madden Research Launch`** (RunLevel `Highest`, LogonType `Interactive`,
   `C:\…\MMCModManager.exe -launch "<pack>"`): start it with `Start-ScheduledTask` or a COM
   `Run()`, and it applies and launches **elevated** — measured 20:25–20:36, `Mu Tune` applied
   (`ModData/Mu Tune/Data/mods.json`: 18 mods, the pack's order, `Mu_FranchiseOnly_b3487916` among
   them) and the game reached `FRANCHISE_LANDING`. Its action carries the pack **literally**
   (`-launch "Mu Tune"`) and a COM `Run("<pack>")` parameter is ignored (no `$(Arg0)` in the
   action), so switching packs means editing the task, and that needs JR (a non-elevated
   `Set-ScheduledTask` gets `0x80070005`).
   **Measured again on the 2026-12-17 update (3491796 → 3495249, `new-build-recovery-dec17`).**
   `MmcHarness.exe info` was the first harness call and took **5 min 56 s** (`game_build` =
   `cache_build` = 3495249, `ebx_readable: true`; Editor cache rebuilt 07:49). JR updated the SDK
   at 07:39 (`TmpProfiles/MADDEN27SDK.dll` 25,131,520 B, sha256 `af57f7e2…b2733f`); on the first
   manager start (07:57) MMC consumed it into `Profiles/`, then spent ~8 min on
   `Loading data (win32/…)` before rebuilding its cache at 08:05 (97,478,050 B) and writing
   `ModData/Mu Base/Data/mods.json` at 08:07. That window title is plain
   `Frosty Mod Manager: MMC Edition` (no `Update Profile SDK` dialog once JR had updated the SDK),
   and the pilot's `--launch-stall` (default 240 s; 180 s here) stops while the manager is still
   loading because it writes nothing under `ModData` during the load, so the stall timer fires.
   **Do not kill it:** leave the manager to finish, then launch again (the tree is reused) or let
   it launch; use `--launch-stall` ≥ 300 on a post-update first start. Also set
   `MMC_CONFIG=/mnt/c/Users/jrere/AppData/Local/MMC/manager_config.json`: a second config under
   `C:\Users\MuAgent\AppData\Local\MMC` makes `config_path()` find two and return no
   fingerprint (`applied_verified: false` with "the Mod Manager config does not say which mods the
   pack enables"). Finally, after a splash dismissal kills `EADesktop.exe`, the next pack launch
   can exit MMC with no Madden window; rerun it once EADesktop is back (two packs each needed one
   retry on 2026-12-17).
4. **On a failure, work through the pack.** Delete only `ModData\<pack>`, never `ModData\Mu Base`.
   Turn mods on and off in halves, one subset per launch, about 4 min each, keeping a
   `manager_config.backup-*` first. Run a set twice before you blame a mod (one exit was noise).

**State after the 2026-11-18 fix.** The `Mu Test` delta against
`manager_config.backup-20261118-201433-before-mod-update-fix.json`: **off:** M27-Pre80Cut65SalaryCapADD40Pr3yVer1-1
(roster), FranchiseMod1.3, Stadium Experience (2.3), Vikings EA Sign Removal, Bengals EA Sign Removal,
Seahawks Stadium Attachment, More Gameday Cutscenes, Mu_FranchiseOnly, Mu_Buf12; **added:**
`Mu_FranchiseOnly_b3487906.fbmod` (on) and `Mu_Buf12_b3487906.fbmod` (present, **off**: it NREs at apply).
That is 40 mods enabled, and it reached `FRANCHISE_LANDING` three times (BB, BB2, PROOF4).
**`Mu Base` got the same delta on JR's word (2026-11-19, backup
`manager_config.backup-20261119-045803-before-mu-base-update-fix.json`), without the face packs, which it
never had.** Its enabled set (40) now equals `Mu Test`'s, so `mod_builder install`'s "Mu Test = Mu Base
+ one mod" stays valid. `ModData\Mu Base` is rebuilt on the next `Mu Base` launch, which needs the UAC prompt approved.
**Franchise Mod 2.1** (Sabos, JR's download of 2026-11-19, `PC_MODS/MMC SABOS M27 Franchise Mod/`) does not
fix it: it is stamped game build **3464873**, still carries the old `Gamemode_Common`/`uipreload_blackbox`
collector ids, and Frosty refuses it alone on 3487906 (`data/pilot_runs/2026-11-19_050755_mod_update_fix_FM21`).
It sits in the Mods folder, off in `Mu Test`. The download's `SabosFranchiseModPatch.exe` has not been run.
**Franchise Mod 2.2 fixes exactly that, and it works: measured 2026-11-19 22:31–22:42 by `franchise-mod-2.2`
(DeepSeek), and the "no simming" hold is LIFTED on that evidence.** `FranchiseMod2.2.fbmod`
(8,446,667 bytes, sha256 `67c426f4…8bcb98`, JR's 2026-11-19 14:17 download) is stamped **game build 3487906** —
the installed build (`MmcHarness.exe info` → `file system head=3487906`) — and carries the **new**
`Gamemode_Common` (`a6a740e5…` where 2.1 had `0d4a66c4…`) and `uipreload_blackbox` (`c20aadae…` where 2.1 had
`bd671990…`) collector ids. In `Mu Test` it replaced 2.1 (which is **removed** from the pack, its `.fbmod` left
in the Mods folder) and is **on**: `Mu Test` is now `Mu Base`'s 40 enabled mods **+ 2.2** = 41, and its only
other difference is the two `Mu_Buf12*` entries that were already there and off, so `mod_builder install`'s
"Mu Test = Mu Base + one mod" still holds. Backups: `manager_config.backup-20261119-145831-before-franchise-mod-2-2.json`
(the 14:58 swap, made by `franchise-mod-verify` before its process died) and
`manager_config.backup-20261119-220016-fm22.json` (this session).
- **It applies with no Frosty refusal.** `launch --pack "Mu Test"` → `status: ok`, `screen: FRANCHISE_LANDING`,
  `applied: {"pack": "Mu Test", "selected": "Mu Test", "entries": 71, "enabled": 41, "files_complete": true}`
  (`data/pilot_runs/2026-11-19_223235_launch`, 1.48 min; a second launch, `…_223446_launch`, reported `ok` on
  `MAIN_MENU_RAIL` and the same applied block). No new `crashlog.txt` in the manager folder (the file there is
  2026-11-19 05:08, from the earlier 1.3 attempt) and no crash-dump burst.
- **The league survives a sim.** On the `CAREER-TUNE-FM22` clone (cloned from the tuning baseline at 15:05, no
  `CAREER-MU*` save touched): `advance --save CAREER-TUNE-FM22 --auto` moved **week 3 → 4**
  (`2026-11-19_223650_advance`, 2.01 min, autosave copied, quit to the list), then
  `sim-season --save CAREER-TUNE-FM22 --to "week 7" --auto` simmed **weeks 4 → 7** in 1.9 min
  (`2026-11-19_223905_sim-season`, `weeks_simmed: 3`, `written: {save: true, autosave: true}`), and
  `boot-game --save CAREER-TUNE-FM22 --to pregame --no-launch` **reopened the save**: `status: ok`, the hub week
  check read **7** against the save's own week 7, and it stopped on `GAME_PREGAME_READY` with
  `football_key: none` (`2026-11-19_224125_boot-game`). The save reads clean (`pc_save_reader`):
  **93 regular-season games played, all 32 teams on 5 or 6 games, 93 wins = 93 losses**, scores 0–52
  (mean 23.0), 3,238 players, 32 depth charts, 127 coaches, 389 prospects, `2026 RegularSeason` week index 6.
  The sha guard recorded each write (`f57ac794… → e26c1c34… → 1dc03dbf…`), no `--allow-changed-save` used.
- **What this does NOT prove:** a full season, an offseason stage, a *played* game (no `watch-game`/kickoff was
  run), any comparison of 2.2's supersim tables against the real NFL bands (that is `/tune supersim`'s job, and
  it now has a pack that sims), and `SabosFranchiseModPatch.exe`, which still has never been run.
**The 40-mod pack is not crash-free:** six launches gave five passes (BB, BB2, PROOF4, RECHECK1, RECHECK2) and one
crash at 59 s off the unchanged tree (`2026-11-19_051013_mod_update_fix_RECHECK`, a minidump plus two CrashDumps).
Treat one crash as noise and relaunch; two in a row means investigate.
**Still not updated:** `Mu Tune` (8 broken mods enabled; the `/tune supersim` pack), `Mu Bench` (5) and
`Mu Base NoStadium` (5). JR is looking for new builds of the roster mod and FranchiseMod1.3. Building our
own roster mod would be a `legacy-replace` of `common/franchise/frantkdata/0/franchise-franchise-binary.ftc`
(2.76 MB vanilla, the roster/salary values inside it). That needs the `.ftc` format first: a `/propose` item.

## 7. A launch queued behind an unanswered EA dialog ("nothing happens")

Not a run signature: no pilot run was involved, and no `Madden27.exe` ever starts. **Measured 2026-11-19**
(`madden-launch-audit`, receipts in `data/pilot_runs/2026-11-19_1659_launch_audit/`: `EADesktop.bak`,
`EALaunchHelper.log`, `route1_maddenapp.txt`, `route2_eadesktop.txt`, `03_madden_client.png`,
`04_route2_client.png`). Symptom: JR clicks Play, then resets the game to base and repairs it, and still
nothing opens, with no process and no error.

**What the logs show.** From 15:20 that day, every launch through the long-running EADesktop instance
(PID 61768, up since 18 Nov) raised EA's **`This game requires permissions`** dialog on the launch splash
(`ui::ErrorDialogForward::show … title=[This game requires permissions], buttons=[2]` in `EADesktop.log`).
Button 0 lets the launch proceed: dialog 1 at 15:20 got it and the game ran 498 s, as did a later launch that
ran 775 s. Button 1 abandons it (dialog 3, 15:42:26, `isGameRunning: false`). **Dialog 4, at 15:42:34, was
never answered.** Its `EALaunchHelper.exe` (PID 63088) sat on `EA Splash Screen` for more than 75 minutes,
logging `RTP launch watchdog: Desktop is running` every 60 s. From then on:
- every Play click (16:10, 16:15, 16:26) logged only `[GAME] Add game [Origin.OFR.50.0006150] with args []
  to pending Launch Request`, queued behind the dead one;
- every new `EALaunchHelper.exe` (15:44, 16:09, 16:12, 16:14, two of them elevated by `MaddenApp`) wrote no
  log line and exited behind 63088;
- EA's repair (`initiateRepair` 16:15, which rewrote `Madden27.exe`, `EAAntiCheat.GameServiceLauncher.*` and
  `preloader_l.dll`) did not clear the queue. The Application event log has **no** Madden fault that day.

`Reconcile system config failed.` appears on every launch, good ones included, so it is not the signal.
The `has-auth:[false]` line is not the signal either (§3).

**Fix.** Kill every EA process, `EADesktop.exe` included, and relaunch. On 2026-11-19 all of them had been
killed by 16:59. After that, both routes went to the title screen with **no** permissions dialog:
- `schtasks /run /tn MaddenApp`: window at +11 s, `Madden NFL 27` at +27 s, OCR `PRESS ANY BUTTON`;
- the EA route (`origin2://game/launch/?offerIds=16425895`): `Madden NFL 27` at +26 s.

**Neither route leaves an elevated game.** `MaddenApp`'s elevated `Madden27.exe` hands off to EA:
EALaunchHelper → EADesktop → `EAAntiCheat.GameServiceLauncher.exe` (its console reads "Launching game
now…") → the real `Madden27.exe`. That last process runs non-elevated (`look` reports `elevated: false`),
so UIPI does not block the pilot's input. Neither the repair nor the reset to base was needed.

**What the reading looks like:** an `EALaunchHelper.exe` with no `Madden27.exe`, the preflight's
`ea-helper` row (§3 cause 5), plus a `requires permissions` dialog with no `buttonIndex` response after it in
`EADesktop.log`. EA's logs that day show **no offline mode**: the FSM was `authenticated` and the launch
telemetry `offline:false`.

**The pilot now does this itself, both halves (JR 2026-11-19, `builder-86`; corrected by `builder-87`).** No click
and no Alt+F4: `launch` and `boot-game` **clear a queued launch after every refusal has passed** (`clear_splash_before_start`,
which `_start_madden` calls *after* the preflight, boot-game's save and sha guards and the manager-open check — so a run
that refuses anyway kills nothing, audit-10 F3): a helper **past its own 60 s watchdog** — the set's age is its
**oldest** PID, and **any** helper PID younger than that is a launch in flight and left alone (`builder-88`, audit-10
N2) — or one held behind EA's unanswered `requires permissions` dialog in `EADesktop.log` is the state §7's queued
Play leaves behind, and then it kills
`EALaunchHelper.exe`, `EALauncher.exe` **and `EADesktop.exe`** — the same every-EA-process clear that worked by hand on
2026-11-19. A helper under 60 s is a launch **in flight** (about 26 s to `Madden27.exe` on the receipts) and is left
alone, and a dialog never overrides it: the dialog counts only when it comes from `EADesktop.log` (never the helper's
log, which records the dialog and never the answer), from the live `EADesktop.exe`, and was raised after the oldest
live helper started and within `EA_DIALOG_MAX_AGE_S` (600 s), so this morning's dialogId 4 cannot justify a kill
(`builder-88`, audit-10 N1). A running `MMCModManager.exe` and a machine that can read neither the age nor a recent
dialog are left alone too; with no stale
helper nothing is queued and the app is left alone, because it receives MMC's launch. A helper the clear could not end
(an elevated one) is the **one post-clear refusal**, before anything starts. Then it **dismisses the splash the moment the game exists** (`_SplashWatch`: on the first poll of the window
wait that sees `Madden27.exe`, by exe name and not by window title, it kills `EALaunchHelper.exe`, `EALauncher.exe`
**and `EADesktop.exe`** — the app is killed too, on JR's ruling: the game holds its entitlement with the app gone, so
there is no sign-in session to protect, and the app is a shell that otherwise survives every launch). It needs no
input into the game's window, so it sidesteps the UIPI wall that blocks a non-elevated key sender on an elevated
game. Nothing else is killed: `EABackgroundService.exe` is a service and `EACefSubProcess.exe` is the app's browser
child, and neither is measured respawning the splash. **Every read and kill goes through the run's own driver**, so a
`--dry-run` reads and kills nothing at all (audit-10 F1), and a kill that ends some PIDs and then meets one that had
already exited records both (F7). `result.json` (and `handback.json`) carries `splash`, with
`prelaunch` (what was alive before the start, what was ended, the helper's age and the dialog reading), `found`/`killed`
(PIDs), `game_seen_at`/`dismissed_at`, and `errors` with `access_denied: true` for a kill the driver refused — an
elevated helper. **A splash never fails a
launch:** nothing to kill, an unreadable process list and a refused kill are all recorded and the run continues.
`--keep-splash` skips both kills and still records what was there, for a run that wants the splash as evidence.
The code: `tools/madden_pilot/jobs.py` (`SPLASH_CLEAR_BEFORE`, `SPLASH_HOLDERS`, `_SplashWatch`),
`tests/test_madden_pilot_splash.py`.

**Measured live, twice, 2026-11-19 20:54–21:07 (`splash-live-proof`, DeepSeek, M-2245, M-2246).** Receipts:
`data/pilot_runs/2026-11-19_splash_cycle1/` and `…_splash_cycle3/` (the two launches), `…_splash_cycle1_preflight_refused/`
and `…_splash_cycle2/` (the two refusals). **Both cycles ran `launch --pack "Default" --no-preflight`**, because EA
Desktop was in **offline mode** — JR forced it at 20:48:37 (`User forced offline through the app menu`,
`manual_offline_forced_by_user` in `EADesktopVerbose.log`) — and the shipped path refuses that in 4 s at its
`ea-offline-mode` row (first refused run, `0.06 min`). Neither cycle showed an EA dialog of any kind: the newest
`dialogId` in every EA log is still **id 4 at 15:42:34**, this morning's queued launch, so the splash rule was not
dismissing a permission-dialog symptom in either run, and nothing was answered or clicked.

- **Cycle 1** (20:54:35 → 20:59:38). `splash.prelaunch` at 20:54:35 found `EADesktop.exe`,
  `EABackgroundService.exe` and `EACefSubProcess.exe`, **no helper**, and skipped with *no stale splash holder* — the
  app was left to receive MMC's launch, as designed. `Madden27.exe` was first seen at **20:55:49, 74 s after the
  start**; the same poll's `found` list reads `EALaunchHelper.exe`, `EADesktop.exe`, `EABackgroundService.exe`,
  `EACefSubProcess.exe`, and `dismissed_at` equals `game_seen_at` — the game seen first, the kill in the same second.
  `EALaunchHelper.exe` **27952** and `EADesktop.exe` **26540** died (the app's `EADesktopVerbose.log` stops at
  20:55:47.9 with no shutdown sequence, and no EA process was left); `EALauncher.exe` was not running. The game
  reached `BOOT_SPLASH` at +117 s, `ACCOUNT_ERROR` at +120 s and a usable main menu (OCR `SPORTS … ULTIMATE TEAM …
  PROFILE UNAVAILABLE`, `steps/0007_MAIN_MENU_RAIL.png`) at **+124 s**, with the app dead.
- **Cycle 2, the unanswered question** (21:01:32, a plain relaunch after closing the game with
  `kill --name Madden27.exe --graceful`, **EA Desktop not reopened by hand**): the pilot **refused in 4 s** at its
  own `ea-client` row — *EA Desktop (EADesktop.exe) is not running: the Mod Manager hands the launch to it* — so as
  shipped the dismissal is **not safe in a loop**: the second launch cannot start until the app is back.
- **Cycle 2b, `--no-preflight`** (21:01:43 → 21:06:46): with nothing at all to clear (`prelaunch.found: []`), the
  hand-off **restarted EA Desktop itself** — `EALaunchHelper.exe` **44728** spawned `EADesktop.exe` **9840** at
  21:02:01 (`IGO_EADesktop_9840.log` `STARTED: 09:02:01 PM`, parent process name `ealaunchhelper.exe`). `Madden27.exe`
  was first seen at **21:02:14, 31 s after the start**; that poll killed helper 44728 and the app 9840 (its verbose
  log ends 21:02:14.391, mid-flight, no shutdown), and the game reached its main menu at **21:02:59 (+76 s)**. So MMC
  **does** restart the app — the only thing in the way of a loop is the preflight's `ea-client` refusal.
- **The receipt under-reported a partial kill (measured in both cycles; FIXED by `builder-87`).** Each `EADesktop.exe`
  kill was recorded as an **`errors`** entry — `taskkill 30988 failed: The process "30988" not found` (cycle 1) and
  `61140` (cycle 2b), both `access_denied: false` — while the app itself **was** killed. Cause: EA's short-lived
  `compatibility32\EADesktop.exe` child (logged as `createProcess … args=[26540] … PID: 30988`) shares the image name,
  and `win_agent.cmd_kill` raised on the first PID that died between its own `tasklist` read and `taskkill`;
  `kill_splash_holder`/`_splash_error` then kept only the error text, so the PIDs that *were* ended were lost.
  **Now** a `taskkill` "not found" is a process that is already gone — recorded on `stale`, not raised — the PIDs that
  died ride back on `killed` (and on an error too), and `killed` holds only names that were alive with at least one PID.
- **Both successful launches still reported `status: stopped`** — `Stuck · waited … for a menu, still on
  MAIN_MENU_RAIL` (`idle-timeout` row) — although the saved frames show a usable main menu. `wait_menu`'s
  `MENU_SCREENS` (`jobs.py:112`) omitted `MAIN_MENU_RAIL`, which `MAIN_MENU_SCREENS` (`jobs.py:3917`),
  `navigate._CLEAR_LOADED_SCREENS` and `step_advance.MENU_LANDINGS` all include; on this vanilla pack the main menu
  reads as the rail (ULTIMATE TEAM highlighted, `PROFILE UNAVAILABLE`), so a launch that succeeded reported failure.
  **FIXED** (`builder-87`, M-2246/M-2247): `MAIN_MENU_RAIL` is in `MENU_SCREENS`, with a launch test that lands on it.
- **Then unmeasured, now measured — the loop, 2026-11-19 22:32–22:35 (`franchise-mod-2.2`).** After the launch at
  22:32:35 the splash watch killed the helper and **`EADesktop.exe` 67432** on the poll that first saw the game
  (`data/pilot_runs/2026-11-19_223235_launch`, `dismissed_at` == `game_seen_at` == 22:33:10, `errors: []`). The
  game was then closed gracefully with the app left dead and **nothing reopened by hand**, and the next
  `launch --pack "Mu Test"` — a plain run, **no `--no-preflight`** — reported the `ea-client` row as
  **`warn`: *EA Desktop is not running: a dismissed app is expected (D38), and the hand-off restarts it;
  recorded, not refused***, applied the pack (`files_complete: true`), the hand-off started a **new**
  `EADesktop.exe` **67868**, and the launch reached a menu in 1.38 min (`data/pilot_runs/2026-11-19_223446_launch`,
  `status: ok`, `MAIN_MENU_RAIL`). **So the loop the `ea-client` refusal used to block is proven live**: no manual
  reopen, no `--no-preflight`, and MMC does restart the app.
- **The pre-launch clear's kill path is still unmeasured, and it is now clear why** (same session, five attempts
  between 22:04 and 22:31). A real `EALaunchHelper.exe` cannot be left alive with no game by anything this box
  can do: it lives exactly as long as the launch it belongs to — its own log is
  `Shared RTP splash is waiting for launch lifecycle events; watchdog interval [60] seconds` followed by
  `AntiCheatProgressMonitor: pid=… exited - stopping`, and it exits within ~10 s of the game dying
  (measured: kill the pilot mid-hand-off → the game starts anyway; kill the game, graceful or hard, at 1 s or at
  60 s → the helper exits; kill `EADesktop.exe` mid-hand-off → EA restarts it and the game starts; kill the
  game's starter `EAAntiCheat.GameServiceLauncher.exe` → the helper stops at once). The one state M-2230 measured
  for 75 minutes — a helper waiting behind EA's **unanswered permissions dialog** — is EA's own stall and cannot be
  created from outside. So the clear's `killed` path stays pinned by its unit tests only, and the branch that can
  really fire on this build is the **dialog** one, which is why audit-10's N1 (bound the dialog's age and prove it
  belongs to the live helper) mattered (§7 above, `69673de2`).

## 8. A franchise load that dies at the offline `PROGRESSION_WARNING` — `M27_Unlockedv84B.fbmod`

Not a signature the index can group by itself: the pilot sees the game **vanish** (no window, no dialog), so the
run lands under `launch-no-window` or `launch-manager-exited`, or as a `Stuck` on the load. **Settled
2026-11-21 on PC-1** (`unlock-mod-verify`, board M-2430/M-2431/M-2441): the cause is the mod
**`M27_Unlockedv84B.fbmod`**, not the launch route.

**The fault, read from the dumps** (`.dmp` under `Documents\Madden NFL 27\CrashDumps`; the repo venv has the
`minidump` package):

```python
from minidump.minidumpfile import MinidumpFile
mf = MinidumpFile.parse(path); rec = mf.exception.exception_records[0].ExceptionRecord
# EXCEPTION_ACCESS_VIOLATION (0xC0000005), ExceptionInformation [0, 0xFFFFFFFFFFFFFFFF] (read -1),
# ExceptionAddress = Madden27.exe base 0x140000000 + 0x119018A
```

**What it looked like before the fix:** ten MMC boots in one evening, all reaching `FRANCHISE_LIST`, confirming
the tile, reading `PROGRESSION_WARNING`, then writing a dump and leaving — while `--direct-exe` on the *same save
and pack* loaded fine. That read as "the route is the discriminator" and was wrong (audit-c1's M-2402): the mod
was on in every one of those runs.

**The measurement that settles it** (both on PC-1, MMC route, `Mu Tune`, one variable — the mod):

| boot | applied set, from MMC's own `ModData\Mu Tune\Data\mods.json` | result |
|---|---|---|
| 41 mods, `M27_Unlockedv84B` absent | MMC route | `FRANCHISE_LANDING → HUB_WEEKLY → GAME_PREGAME_READY`, week 4 = save week 4 |
| 23 mods, `M27_Unlockedv84B` absent | MMC cold boot | same chain |

Four more scored seasons afterwards wrote **no dump at all** (last dump on the box: 2026-11-20 19:08).

**The rule: a pack that carries `M27_Unlockedv84B.fbmod` is not trusted for a franchise load.** It is off in
every PC-1 and PC-2 `Mu *` pack since 2026-11-21 (`Mu Base`, `Mu Test`, `Mu Tune`, `Mu Bench`, `Mu Base
NoStadium`), so `pipeline/mod_packs`' per-game packs inherit a clean base. **`False` in `manager_config.json` is
not proof** — MMC skips the copy when the pack name already matches, so an edited pack can launch the previous
tree (PC2_RUNBOOK §2). The proof is the applied directory naming its own mods: `mods.json` under
`ModData\<pack>\Data`, or the tree rebuilt from nothing.

**Retired reading:** "MMC dies, `--direct-exe` survives" is not a route finding — both routes ran the same mod.
