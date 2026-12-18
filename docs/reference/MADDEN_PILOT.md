# Madden Pilot

The pilot drives Madden 27 on JR's PC so Madden can run experiments while JR is away. It launches the game with a mod pack, checks mods, changes a setting, sims a tuning franchise forward and quits, leaving the save for Project Mu to read. Plan: [`MADDEN_PILOT_AND_TUNING_PLAN.md`](../done/MADDEN_PILOT_AND_TUNING_PLAN.md). Skill: `/madden <task>` (`.claude/skills/madden/SKILL.md`).

## 1. How it works

| Layer | File | Runs in | Does |
|---|---|---|---|
| Driver | `tools/madden_pilot/win_agent.py` | Windows Python (`C:\Madden27Modding\MuPilot\venv`, `MU_WIN_PYTHON`) | `windows`, `focus`, `look --ocr [--hash]` (captures Madden's client area with mss, reads it with Windows OCR, and with `--hash` also returns a 64-bit average hash of the frame — the cheap "has the picture changed?" test a steering loop polls instead of OCR-ing every frame), `look --digest [--no-save]` (a 160×90 greyscale sha1 fingerprint — the *exact* "same picture?" test hash-first looks need, where the 8×8 aHash is too coarse to see a changed digit; `--no-save` keeps the PNG in memory so the look costs no write across the WSL share, and every look returns `timing_ms` split into `capture`, `ocr` and `save`), `wait_change --title T --digest D --timeout S` (blocks until the picture differs from D, clamped to 10 s: the change-driven wait `Pilot.idle` uses), `key` (hardware scan codes through SendInput; **one key command has one 40 s deadline**, every retry and every `--times` press included, so no command can outlast `win.call`'s 60 s wrapper timeout, and `--no-window-retry` sends once — the pilot passes it for Space), `click` (a **mouse** press, added JR 2026-11-29: `--x/--y` for a known point, `--title T --phrase P` for a window that has its own top-level surface, or **`--screen --phrase P --anchor A…`**, which captures the whole virtual desktop, requires an anchor phrase to read on the same frame and presses the phrase nearest it — the EA offline splash's `Continue with local data` is a *child* of a layered full-screen window, so no window rect holds its pixels and its label OCRs clipped as `ntinue with local data`; a layered, covered or elevated window is refused rather than pressed), `record` (a frame burst, below), `run`, `kill`, `processes --names A,B` (read-only: is each image running, with its PIDs and the oldest one's age — the splash clear's read), `kill` (`kill --graceful` = `taskkill` without `/F`, so the game and its anti-cheat shut down in order for the next launch; the default is still the hard `/F` terminate; `Madden27.exe`, `MMCModManager.exe`, the EA splash helpers `EALaunchHelper.exe` and `EALauncher.exe`, and — since the splash dismissal of 2026-11-19 — `EADesktop.exe`; the anti-cheat launcher, `EABackgroundService.exe` and `EACefSubProcess.exe` are still refused; a `taskkill` on a PID that had already exited is reported on `stale`, not raised, and the PIDs that died ride back on `killed`). **Inside a test the driver refuses before anything runs** — never `kill` or `run`, and no command at all without `MU_ALLOW_WIN_IN_TESTS=1` (`tests/conftest.py` refuses any `win.call` from a test as well) — because a unit test really killed the live game on 2026-11-13 (audit-11 M-1440/M-1442 F1). One JSON line per command. A window that is missing for an instant is waited for, not failed on: `wait_for_window` re-enumerates for 1.5 s, re-shows a Madden window hidden with `SW_HIDE` first, and `key` retries an **unsent** press up to 3 attempts before handing back the same `no window matches` error — all three inside the command's own 40 s (`KEY_DEADLINE_S`), and a successful retry reports `window_retries` (P4-06, 2026-11-13; the bound corrected 2026-11-13 by audit-11 F2 after one `key` was measured to run about 78 s, and re-armed once per `--times` press until audit-16 LOW-2 moved it outside that loop, where `--times 2` measured 66.7 s). `find_window` takes only `Madden27.exe`'s window (or a window whose exe cannot be read, for the fake drivers) and prefers a non-minimised one, so the elevated Mod Manager window, whose title also carries the game's name, is never acted on even when another matching window's exe is unreadable (audit-h5 F3). `navigate.Pilot` reads `window_retries`: a cursor press that was retried clears the pilot's screen and cursor and looks again before the next action, because a re-created window means a load or a mode switch. The retry is on `wait_for_window`, so it is not limited to `key`: a `look`, `focus` or `record` while Madden is not running pays the same 1.5 s wait once, and `raise_window` sweeps the hidden windows once per `wait_for_window` call (so up to once per attempt, not once per command). **The WSL interop flake is retried for reads only** (`WSL_VSOCK_INTEROP.md` §5.3/§6, `builder-34` 2026-11-17): when a call prints no JSON with `UtilAcceptVsock`/`accept4 failed 110`, `win.call` sends it again — a retryable verb (`windows`, `focus`, `look`, `kill` by name) gets up to 3 tries with a 4 s backoff, all inside the call's own timeout; `key` is **never** retried (the press may already have happened), nor are `run` and `record`. A bare no-JSON failure is not retried. |
| Record | `tools/madden_pilot/win_agent.py record` | Windows Python (`C:\Madden27Modding\MuPilot\venv`, `MU_WIN_PYTHON`) | A burst of client-area JPEGs with mss into `--dir` (`frame_0000.jpg`…): `--seconds` **1–600**, `--fps` 1–10 (`MAX_RECORD_FPS`), `--width` downscale, and `look --hash` for a frame fingerprint. It returns `frames`, `fps_actual` and `size`, and checks the abort gesture on every frame, so a corner hit stops the burst and keeps the frames written so far. `win.call` sizes its timeout from the burst's own `--seconds`, and **`tools/madden_pilot/capture.py`** (`capture(dir, seconds, fps=5, width=960)`) is the reusable form: back-to-back 30 s bursts under one directory up to the 600 s cap, every frame kept in order and a failed burst returned with the frames it already wrote (~28 MB a minute at 5 fps/960 px). The cap was 30 s until 2026-11-13, when a halftime show — over three minutes — was cut off mid-report; `watch-game --record-seconds N` now records its own hold through `capture.capture`, started before the hold (i.e. before the last snap) and stopped when it ends. Used through `spike-record` and `watch-game --record-seconds`. |
| Wrapper | `tools/madden_pilot/win.py` | WSL | `call(cmd)` runs the driver and converts paths with `wslpath -w`. A long-lived loopback agent per seat serves the commands in one process (protocol and setup: [`WSL_VSOCK_INTEROP.md`](WSL_VSOCK_INTEROP.md) §5.4), so `call` tries Seat 2's bridge, then Seat 1's agent, then one process per command; `transport_info()` reports which one served the last call (`daemon`, `bridge`, `spawn`) and every look records it. |
| Catalog | `tools/madden_pilot/catalog.json` | WSL | Every screen seen so far: its OCR test, its exits, which labels Space may accept, and its safety flags. The `doc` array at the top explains each field. An entry may carry `also`, another measured OCR reading of the **same** screen (`TITLE_SCREEN`'s `SPORTS / PRESS ANY BUTTON` frames, §3.1); its other top-level block, `unknowns`, holds the frames that are recognised but are deliberately **not** screens — a load, the sim overlay, another window, a blank capture (§3.1). |
| Classifier | `tools/madden_pilot/screens.py` | WSL | `classify(frame)` returns the first screen in catalog order whose words match, else `UNKNOWN`; an entry's `also` readings are alternative tests that still obey its `none`/`line_is`, and `unknown_signature(frame)` names an UNKNOWN frame from the `unknowns` block (a load, the sim overlay, a blank capture, …) without ever classifying it (§3.1). `border_highlight` reads the **selected row** from the screenshot by containment: the row's own text must lie inside a filled selection band or between an outline's two border runs (a tall portrait card such as `FRANCHISE_LIST`'s tiles is found by pairing its far-apart top and bottom border lines, which must agree on both edges); a row's light fill that surrounds its text is also read from its two thick, text-adjacent bright bands when the fill merges with a bright background behind the menu and their run edges disagree, bounded to one row's height so a light table panel is never a selection; a truncated label is named only through a screen's `aliases`, and an unreadable selected row reads `None` rather than borrowing a neighbour's border. |
| Navigation | `tools/madden_pilot/navigate.py` | WSL | `Pilot`: `look` (**hash-first**: the full look asks for `--ocr --hash --digest` in one driver call and **re-captures an empty OCR read** up to twice, because Windows OCR returns `words: []` at random and believing it reads a clear screen as UNKNOWN; `frame.hash` carries the fingerprint, and a frame whose 160×90 digest equals the previous one reuses that frame's OCR and PNG instead of paying for another — §5.7), `press` (its `hold` defaults by screen: **0.4 s in-game** — a tap only moves the highlight, never activates a row or snaps the ball, JR 2026-11-13 — and the 0.08 s tap elsewhere; its `wait` stays a plain sleep), `idle` (a wait that ends as soon as the picture changes, used by `wait_for`, `_settle`, `goto` and the two `jobs` menu waits — §5.7), `wait_for`, `goto` (shortest route over the exits, re-planned after every hop), `confirm_on` (Space only on allowed labels, with the highlight checked), `highlight` (one verified arrow per look, its direction read from the selected row's own box. On a screen whose catalog entry says `unreadable_selection: stop` — `GAME_PREGAME_READY` — an unreadable selection is re-read once without pressing and then stops `Stuck`, so the cursor is never moved by a press the pilot cannot justify; every other screen keeps the measured blind arrow, because some selected rows never OCR and one arrow is the only way off them: `QUIT_CONFIRM`'s NO on 110 of 159 captured quit frames, `HUB_GAMEDAY`'s ADVANCE WEEK and `HUB_WEEKLY_DRAFT_CARD`'s DRAFT likewise), and the stops. `look` also owns the unknown-screen rules: a known-unknown's `policy: handback` stops on sight, `policy: wait` gets its own `max_s` (and, on an entry with `back_on_timeout`, one Back when it runs out — M-3115), and an unrecognised frame that does not change for 15 s **and** 3 looks is frozen — one Back when the last known screen says `unknown_back` and a recovery loop (`recovering()`) is running, otherwise a stop with `frozen` and `nearest` in `stop.json` (§3.1, §5.7). Every step JSON carries `t`, `timing_ms` and `transport`; a reused one also carries `repeat_of`. |
| Jobs and CLI | `tools/madden_pilot/jobs.py`, `__main__.py`, `checks/` | WSL | The jobs below, `python3 -m tools.madden_pilot <job>`, and the `--dry-run` fake Madden. |

Facts from the spikes (2026-10-30):
- **Not elevated.** Madden runs as the normal user, so SendInput reaches it.
- **The window.** It is called `Madden NFL 27`: a 2560×1440 borderless popup at (0,0).
- **It minimizes whenever it loses focus.** The driver refocuses it before every look and key, and refuses to press a key when it can't. During a run, Claude must be minimized or on another monitor.
- **OCR.** Windows OCR reads labels and headings exactly. It garbles stylised numbers (`OVR` reads as `WR`, `$10.9M` as `SIO.9M`), so screens are classified on labels. Stats always come from the save file, never from OCR.
- **Abort.** Moving the mouse to the top-left screen corner aborts, and so does **holding the right mouse button** (useful when a run keeps taking the focus): the driver checks both before every key and every capture, including inside a focus wait.

## 2. Keys (PC, from the on-screen hints)

| Catalog name | Key | Meaning |
|---|---|---|
| `select` | Space | Select, accept, continue. Only ever pressed through `confirm_on`. |
| `back` | Backspace | Back. On the hub it opens the quit dialog. |
| `tab_prev` / `tab_next` | Z / C | Previous / next top tab of the franchise hub. |
| `savepoint` | Tab | Create Savepoint (hint on GAMEDAY and the Weekly Hub). |
| — | arrows | Move the highlight. One press is one step while Madden has focus. |
| — | Q | **Delete** on the franchise list, Hold to Delegate on the Weekly Hub. Forbidden on both. |
| — | E | Random Team on the team choice. Forbidden. |
| — | T | Profile. Not used. |

Esc backs out of nothing seen so far.

## 3. Screens in the catalog

Screenshots are in `C:\Madden27Modding\MuPilot\spike\` (WSL: `/mnt/c/Madden27Modding/MuPilot/spike/`). Each has a `_small.png` copy. The table is in catalog (classification) order.

| Screen | What it is | Spike screenshots | What the pilot may do |
|---|---|---|---|
| `ROSTER_LIST` | The team's **full roster list**, opened by `HUB_ROSTER`'s own `ROSTER` row: a list of players with the selected player's card preview on the right and the footer `SELECT VIEW PLAYER CARD / SORT / BACK`. It is **the only route to a healthy player** — the injury report can never list one (M-1892 FINDING A). **MEASURED LIVE 2026-11-17** (`tier-t-verdict` `steps/0155_ROSTER_LIST` = `proof/09_roster_list_first_live_look.png`, the Panthers' 14-man page): the anchors hold — `VIEW PLAYER CARD`, `PLAYER NAME` and `SORT` all read, the card-preview column is there, and **none** of the injury table's own words (CONV, INJURY, LEN, IR, RET, CURRENT STATUS, DURATION) is on the frame, which is what keeps an injury look out of this entry (it lists before `INJURY_LIST`, and the injury frame still falls through to its own entry). Its columns are the roster's own: `NAME`, `POS`, `AGE`, `OVR`, `DEV`, `MOR`, `SAVINGS`, `PENALTY`. | live 2026-11-17 (`data/pilot_runs/2026-11-17_2235_tier_t_verdict/steps/0155_ROSTER_LIST`; fixture `tests/fixtures/pilot_playeredit/roster_list_0155`) | Space acts on the selected **row** (`SELECT VIEW PLAYER CARD`) — never on an edit, a trade, a release or an advance: `confirm_ok` is the wildcard because the row is a live name, `confirm_needs` holds `VIEW PLAYER CARD` on the frame, and `confirm_needs_highlight` demands the border on the exact row the caller names. Back returns to `HUB_ROSTER`. |
| `INJURY_LIST` | The injury report's player list, opened from `HUB_ROSTER`'s INJURY REPORT row (live 2026-11-17): a table of the injured players (NAME, CONV, POS, OVR, INJURY, LEN, IR, RET), the selected player's card preview on the right, and a footer `SELECT VIEW PLAYER CARD / C SORT / BACK`. The plain `ROSTER` row opens the full list, now catalogued as `ROSTER_LIST`, which is listed **before** this screen: the injury table always draws CONV / INJURY / LEN / IR / RET / CURRENT STATUS / DURATION and `ROSTER_LIST` refuses every one of those words, so a roster frame reads there and an injury frame falls through to here unchanged. **It read as `GAME_PREGAME_PIVOT` on the parent catalog** (it carries OVR and BACK), which is why it is listed ahead of the in-game screens. | live 2026-11-17 (`data/pilot_runs/2026-11-17_playeredit_try/steps/0005`) | Space acts on the selected row (`SELECT VIEW PLAYER CARD`), so the confirm is the row the caller names and the border must be read on it (`confirm_needs_highlight`). Nothing here changes state. |
| `DELETE_CONFIRM` | Any dialog about deleting a franchise. Not seen yet; the words are guesses. | — | Nothing. **Forbidden**: the run stops on sight. |
| `EXIT_MADDEN` | `EXIT MADDEN? / Are you sure you want to exit Madden? / YES - EXIT TO DESKTOP`, opened by Backspace on the main menu. Its NO is the default and is never OCR'd, and Backspace does not close it. | 2026-11-10 (p2-finish) | Space takes NO and dismisses it (JR, 2026-11-10). Up is forbidden, so YES can never be reached, and the pilot never presses Back on the main menu. |
| `INCOMPLETE_TASKS` | `INCOMPLETE WEEKLY TASKS / Choose this year's draft class before advancing. / CLOSE`, drawn over the hub when ADVANCE WEEK is taken before the draft class is delegated. | 2026-11-10 (p2g) | Space on CLOSE, then delegate on `HUB_WEEKLY_DRAFT_CARD` and advance again. Listed before the hub screens, whose tab row stays readable behind the banner. |
| `QUIT_CONFIRM` | `WARNING / Are you sure you want to quit? / YES / NO`, opened by Backspace on the hub. NO is highlighted on arrival. YES writes `<save>-AUTOSAVE` and returns to the franchise list. | `b3.png` | Up then Space on YES, **only** if the loaded franchise is `TUNE-*` or JR allowed it (`quit_guard`). NO is always allowed. |
| `PROGRESSION_WARNING` | `PROGRESSION WARNING / Unable to connect to EA servers… / PROCEED WITHOUT PROGRESSION / CANCEL`, drawn over the franchise list when a franchise loads offline. Proceed is highlighted. The franchise then loads in about 25 s. | `b6.png`, `b6_crop.png` | Space on Proceed: `PROCEED WITHOUT PROGRESSION` is the only **confirm** a load or a step suggestion makes. `CANCEL` is the **back-out only** — the catalogued exit back to `FRANCHISE_LIST` that loads nothing, which is why the border check still reads it and why it stays in `options` and `confirm_ok` (D13, M-1792 NEW-A). A confirm step has to be in `confirm_ok`; no load and no step suggestion ever names `CANCEL`. Do not drop that exit: without it the route back to the list went Proceed → hub → Back → quit YES, which loaded the franchise and quit it, writing `<save>-AUTOSAVE`. |
| `LEAGUE_SUCCESS_DIALOG` | The league's own `SUCCESS` panel — a big **SUCCESS**, one sentence and an **OK** button — drawn over whatever it interrupted (a player card, a hub, a list). The card underneath keeps drawing and OCRing while the rail behind dims. **MEASURED 2026-11-21 on PC-2, twice:** `SUCCESS / The Bills have signed FS C.Bishop to the practice squad.` over Bishop's card, and the same shape with `DT L.Jackson`; the OK button **never OCRs**, the frame's last words are the sentence plus `SELECT`. **The pad does not dismiss it — Space and Enter were both pressed and it stayed up.** One **left click** on the OK at **(960,887)** at 1920x1080 closes it and the card re-classifies on the next look. | `data/facescan/cohorts/buf_12/in_game/_route_pc2/steps/0131_UNKNOWN.png` and `0026_UNKNOWN.png` (PC-2, 2026-11-21) | **Nothing by pad.** The entry is `no_route` with `space`/`enter`/`back` forbidden: `plan`/`goto` stop here with zero keys, because a Space on the dimmed card underneath is exactly the harm this row exists to prevent. The measured exit is the OK click, which the pilot has no command for; the Tier T capture driver performs it. A run that meets this dialog without a click stops. |
| `FRANCHISE_PATCHING_SUCCESS` | `FRANCHISE PATCHING SUCCESS / Your offline Franchise has been patched to the latest version.` with one **unlabelled** `SELECT` hint and no button label, drawn over the load on the first load of a clone made **before game build 3487906** — after `PROGRESSION_WARNING` or on its own. It stays on screen until one Space is spent on it; the run that measured it sat on it for 35 looks (120 s) and handed back because the parent catalog read the frame UNKNOWN. | 2026-11-20, `data/pilot_runs/2026-11-20_083743_sim-season/steps/0015_UNKNOWN.png` (fixture `tests/fixtures/pilot_offline_modals/franchise_patched_0015`); PC-2 the same day (M-2376, M-2382) | One `dismiss` — Space on the focused default, the guarded press `ACCOUNT_ERROR`'s unlabelled OK takes — and the load continues into the hub. Nothing on the frame is a confirmable label (`confirm_ok` is empty), so `step_advance` offers `step-do --action dismiss`. The landing hub is not measured (PC-2's boot reached a regular-season game week; `HUB_BYE`/`DRAFT_HUB` are listed because a load can land there), so `goto` re-plans from the hub that actually arrives. The post-patch baseline (D40) was hand-patched once and no longer raises it; every older clone does. |
| `ROSTER_DECISION_PROMPT` | The prompt behind a Weekly Hub roster card (`PLACE ON INJURED RESERVE / KEEP ON ACTIVE ROSTER`, `ACTIVATE FROM IR / KEEP ON IR`). In the spike one blind Space put R. Walker on IR on the clone. | `c4.png` | Never Space, and no policy can lift that (`never_select`). Never a route target. If the pilot lands here, it backs out. |
| `COACH_PROGRESS` | After a simmed week: three tabs, `COACH PROGRESS`, `LOADOUT PROGRESS` and `UNLOCKS`, with CONTINUE. The only interrupt after NEXT WEEK. | `b10.png`, `c1.png` | Space (CONTINUE) through each tab (`repeat`), then the Weekly Hub. **It can be turned off:** a team setting disables the ability recap, and then Next Week goes straight to the next week's Weekly Hub (JR, 2026-10-31). Turn it off in the baseline save. |
| `WEEKLY_RECAP` | The week recap video. It never plays on its own. In the spike a Space on GAMEDAY's recap tile started it. | `e2.png`–`e5.png`, `f1.png`–`f6.png`, `g1.png`–`g6.png`, `h1.png` | Recovery only: Backspace steps out one segment at a time, up to 15 (`wait_or_back`). The frames between are UNKNOWN. |
| `ADVANCE_MENU` | Opened by ADVANCE WEEK: `READY TO ADVANCE`, `FORCE ADVANCE`, then under `JUMP AHEAD`, `SIM TO MIDSEASON`. In the all-user league READY TO ADVANCE cannot run the week: one Down reaches FORCE ADVANCE (JR, 2026-11-10). The menu opens where it was last left, and READY TO ADVANCE often fails OCR — its border is then credited to FORCE ADVANCE, Space takes READY and the menu closes without moving the week (2026-11-10, p2g week 3). | `b9.png` | Three Ups (they clamp on the top item) then one Down pin FORCE ADVANCE by position, then Space. NEXT WEEK (older leagues) is also allowed; jump-ahead is not. |
| `FORCE_ADVANCE_CONFIRM` | `ATTENTION / You have selected to skip ahead multiple weeks. Are you sure you wish to continue?` with `SIM AHEAD` and `CANCEL` (CANCEL selected). | 2026-11-10 (P2-01) | Up then Space on SIM AHEAD. |
| `CHOOSE_TEAM` | `OFFLINE > NFL PRESEASON ROSTER > CHOOSE TEAM > CUSTOMIZE`: the in-franchise create-new-character team grid (4×8), which a `USER_TEAMS` overshoot can open (one Down past the last row, 2026-11-17). Its own footer row is `RANDOM TEAM BACK`. | `look1.png`; live 2026-11-17 (`data/pilot_runs/2026-11-17_2235_tier_t_verdict/steps/0075_CHOOSE_TEAM.png`) | Nothing is chosen here and no Space is allowed (`confirm_ok` empty, `forbidden_confirm`). E (Random Team) is forbidden. **Backspace leaves the create-character flow for `HUB_WEEKLY`** — measured on that run's own frames (`0075_CHOOSE_TEAM` → `0076_HUB_WEEKLY`) — and that is the entry's only exit, so it is a way out and never a route in: nothing exits to this screen, so no plan can choose one. |
| `FRANCHISE_LIST` | `CURRENT FRANCHISES`: save tiles without the `CAREER-` prefix (`TUNE-SPIKE`, `ALLUSER`, `MU2026`, …), newest first, then `CREATE NEW LEAGUE`. Left/Right move. The highlight is a white border. | `b5.png` | Highlight a `TUNE-*` tile and Space to load it. No other tile is ever confirmed, except a `CAREER-MU*` save's own tile on a `sim-season --managed` run (§5) or `catch-up`'s own save. Q (Delete) is forbidden. |
| `HUB_OPTIONS` | The OPTIONS hub tab (live and `_nav/0029`, `0030`, 2026-11-17): a menu — USER SETTINGS (selected on arrival), LEAGUE SETTINGS, GAME OPTIONS, XP RATE SLIDERS, GAMEPLAY SLIDERS, **USER TEAMS**, DEMAND RELEASE, RETIRE — under a tab row whose own OPTIONS word does not OCR while the tab is lit. Anchored on `GAMEDAY` + `USER SETTINGS`. | `_nav/0029.png`, `0030.png`; live 2026-11-17 | Only `USER TEAMS` is confirmable (it opens the user list, nothing more); Back leaves; Z goes one page left in the ring. |
| `HUB_ROSTER` | The MANAGE ROSTER hub tab (live 2026-11-17, the page whose tab row OCRs `MANAGEROSTER`): a left menu ADJUST LINEUP, ROSTER, CONTRACTS, DEPTH CHART, TEAM SALARY, INJURY REPORT, TRADE, FREE AGENCY, SCOUTING, FORMATION SUBS, AUTO SUBS, TEAM SCHEMES over the team's status and mindset cards. | live (`data/pilot_runs/2026-11-17_playeredit_ring/steps/0003`) | `INJURY REPORT` opens the injured-player list; **`ROSTER` opens `ROSTER_LIST` and is confirmed from the selection rectangle, not from its label** (see below). ADJUST LINEUP, CONTRACTS, DEPTH CHART, TRADE, FREE AGENCY and the rest are refused. Its row labels OCR in fragments (`AUTO` for AUTO SUBS, `FORMATION` / `SUBS`), which is what `['walk', LABEL]` and the entry's `aliases` are for. **`ROSTER`'s label is unreadable while selected; its rectangle is not (measured 2026-11-17, builder-44 — this supersedes builder-42's "the route does not need it", M-1878, because the injury report can never show a healthy player):** on `data/pilot_runs/2026-11-17_playeredit_list/steps/0013_HUB_ROSTER.json` the rail reads `ADJUST LINEUP` (y=139) then `CONTRACTS` (y=265) and nothing in the 52-px row between them, so `border_highlight` can only answer None. The selection **rectangle** is readable: one bright band, 184–241 px (58 px, one row), wholly inside that 126-px gap — while a selection on a NEIGHBOUR leaves only an 18–19 px sliver inside the gap (`0012` and `0003` with ADJUST LINEUP selected, `0014` with CONTRACTS selected) and `0015` leaves nothing. So `row_anchors` maps `ROSTER` to `[ADJUST LINEUP, CONTRACTS]` and `Pilot.confirm_on` accepts the row only when the label's own box is **absent**, exactly one row-height band sits inside the gap, and `ROSTER` is in `confirm_ok`. Any other read is a **stop with no Space**; `walk`/`highlight` are unchanged and still cannot read the row. |
| `USER_TEAMS` | OPTIONS → USER TEAMS (live and `_nav/0031`, 2026-11-17): the league's 32 users in one table — USER NAME, AUTO, CHARACTER, COMMISSIONER, READY, POS, TEAM NAME, LEGACY SCORE, SALARY CAP PEN — the selected row outlined, a coach portrait above, footer `SELECT / C SORT / E NEW CHARACTER / BACK`. | `_nav/0031.png`; live 2026-11-17 | Space opens that row's ACTIONS and changes nothing; the confirm is the row the caller names (border checked, `confirm_needs_highlight`). `e` (new character) and `q` are forbidden. Back returns to HUB_OPTIONS. |
| `USER_TEAM_ACTIONS` | The ACTIONS menu a user row opens (`_nav/0032`, 2026-11-17): heading ACTIONS, `Select an action:`, six rows — SWITCH TO THIS CHARACTER (highlighted), TOGGLE AUTOPILOT, MAKE LEAGUE OWNER, CLEAR CAP PENALTIES, MAKE COMMISSIONER, RAISE MORALE TO 50. | `_nav/0032.png` | **Exactly one allowed confirm: `SWITCH TO THIS CHARACTER`** (it re-points the franchise's user, in-memory until the franchise is saved). The other five are live league state changes and are refused, so no policy can press them. It has no exit edge by confirm: a switch ends the route. |
| `PLAYER_CARD` | A player's card (`_nav/0023` with EDIT PLAYER selected, `0028` with the rail's dim hover on RELEASE, 2026-11-17): tabs OVERVIEW / PERSONA / PROGRESSION HISTORY / ABILITIES / TRAITS, the name, PLAYER PROFILE, PLAYER ARCHETYPES, CORE ATTRIBUTES, and a rail GOALS, VIEW IN DEPTH CHART, STATS & CONTRACTS, REMOVE AS CAPTAIN, ADD TO TRADE BLOCK, TRADE AWAY, RELEASE, EDIT PLAYER. **The rail is eight cards on a measured grid (2026-11-18, builder-64; `tier-t-verdict` steps 0157-0167):** the selected card is a white rounded outline 95 px tall whose top is `131 + 91*k`, GOALS 131-225 through EDIT PLAYER 768-862, and it is the only bright card-height run in the rail's column — an unselected card draws only its ~32-row icon. The card **opens with GOALS selected**, so reaching EDIT PLAYER is **seven Down presses**, each verified by re-reading the outline (`Pilot.rail_walk`) and read again by `confirm_on` before Space. The outline is the only read for three cards — `VIEW IN DEPTH CHART`, `REMOVE AS CAPTAIN` and `ADD TO TRADE BLOCK` wrap onto two OCR lines, so `border_highlight` answers None on them while the walk still moves. | `_nav/0023.png`, `0028.png`; live 2026-11-17 (a rookie's rail differs: SET AS CAPTAIN, MOVE TO PRACTICE SQUAD); the walk's own frames `tests/fixtures/pilot_playeredit/player_card_{goals_selected_0158,rail_row2_0161 … rail_row8_0167}` | Only `EDIT PLAYER` is confirmable. RELEASE, TRADE AWAY and ADD TO TRADE BLOCK are live roster writes and are refused; Space needs the outline (or the border) on EDIT PLAYER first. **The grid is not a per-player rail (2026-11-24, audit-c1 M-2438 F1 on `14adc0b2`):** a rail whose visible row labels are not `rail.rows` in order is a stop **before any key**, the outline may name a row only when that row's own words are inside the outlined band, and a transaction card inside the band is always a stop — the deny-list is `navigate.RAIL_TRANSACTION_WORDS`, fifteen words: MOVE TO, PRACTICE SQUAD, PLACE PLAYER ON IR, PLACE ON IR, SET AS CAPTAIN, REMOVE AS CAPTAIN, ADD TO TRADE BLOCK, TRADE AWAY, WAIVE, CUT, DEMOTE, SIGN, RE-SIGN, PROMOTE, RELEASE, matched whole-word or with the OCR's lost spaces (`TRADEAWAY`, `RESIGN`); eight of them are the ones `f932780c` added (`TRADE AWAY`, `ADD TO TRADE BLOCK`, `REMOVE AS CAPTAIN`, `WAIVE`, `CUT`, `PLACE ON IR`, `DEMOTE`, `RE-SIGN`) — **and the band is also an allow-list:** when it read any word at all, `EDIT PLAYER` itself must be inside that band before Space, whatever the border read says, so a border misread as `EDIT PLAYER` over a `TRADE AWAY` band presses nothing; an outline that **is** found but whose band read no words at all is a stop as well (audit-c1 M-2521's LOW, 2026-11-24), because nothing then proves which card is under it; the entry also carries `confirm_needs: ["EDIT PLAYER"]`, so a frame without those words takes no Space. Back returns to whichever list opened the card — `INJURY_LIST` or `ROSTER_LIST` (same Backspace; `goto` re-plans on the page it lands on). |
| `PLAYER_EDIT_APPEARANCE` | The EDIT PLAYER screen on its APPEARANCE tab (`_nav/0025`, live 2026-11-17): a large, lit 3D close-up of the head with `A/D ROTATE`, and a two-row panel HEAD (selected) / PHYSIQUE. **This is Tier T's acceptance surface.** | `_nav/0025.png`; live (`2026-11-17_playeredit_edit/steps/0015`) | Nothing is pressed: Space enters the head chooser, a save edit, so the screen is `never_select`. Back raises `PLAYER_EDIT_EXIT`. |
| `PLAYER_EDIT` | The EDIT PLAYER screen on its PLAYER INFO tab (`_nav/0024`, live 2026-11-17): a full 3D character render over a form — FIRST NAME, LAST NAME, POSITION, JERSEY #, HANDEDNESS, COLLEGE, AGE — and the six-tab row. | `_nav/0024.png`; live | Nothing is confirmable (`never_select`, empty `confirm_ok`): every field writes into the save. Back raises `PLAYER_EDIT_EXIT`. On this screen one C moves one tab (measured), so APPEARANCE is five presses from PLAYER INFO. |
| `PLAYER_EDIT_EXIT` | `DONE EDITING / Would you like to save your changes?` with SAVE CHANGES, DISCARD CHANGES and CONTINUE EDITING (`_nav/0026`, `0027`, live 2026-11-17). **SAVE CHANGES is highlighted on arrival**, and two frames with the same OCR differ only in which row is lit. | `_nav/0026.png` (SAVE), `0027.png` (after one Down: DISCARD); live | Never SAVE: `confirm_ok` is DISCARD CHANGES and CONTINUE EDITING, and `Pilot.discard_changes` moves to DISCARD CHANGES, reads the border back and only then presses. An unreadable selection is a stop. |
| `HUB_OTHER` | The hub tabs that have no name of their own — **COACH CENTRAL** and **LEAGUE** — and any page whose own words only partly read, matched on `GAMEDAY` plus the open page's own words (`ADJUST LINEUP`, `DEPTH CHART`, `TEAM SALARY`, `STATS & AWARDS`, `LEAGUE SETTINGS`, `USER SETTINGS`, and since 2026-11-17 the two pages' own menus: `MY STAFF`, `STAFF PROGRESS`, `WEEKLY ABILITIES LOADOUT`, `STAFF ABILITIES`, `TRAINER ABILITIES`, `NFL STANDINGS`, `LEAGUE TRANSACTIONS`, `LEAGUE HISTORY`). Anchoring on the tab row's `COACH CENTRAL` failed whenever OCR garbled it (`COACHCENTUL`), and the page then matched HUB_GAMEDAY and the pilot walked onto another tab (2026-11-10). **2026-11-17:** `HUB_ROSTER` and `HUB_OPTIONS` now carry the MANAGE ROSTER and OPTIONS pages by name, because one name for three pages is exactly what made MANAGE ROSTER reachable only intermittently by hand (M-1868 §3). **The other two pages' gap is now closed (builder-42, M-1878):** a COACH CENTRAL page and the LEAGUE page on draft week used to read `HUB_WEEKLY`, because the hub's tab-row anchor is shared by every hub page and its `any` list took the tab row's own words. Those pages' menu words are now in `HUB_WEEKLY`'s `none` list, so the page falls here instead — and on draft week, when the `GAMEDAY` tab is replaced by `DRAFT`, an `also` reading repeats the same page words under `DRAFT`. It is the same screen either way. Replayed over all 9,081 saved looks it moves exactly 11 frames (`HUB_WEEKLY` → `HUB_OTHER`: 9 COACH CENTRAL, 2 LEAGUE) and no other frame, and none becomes UNKNOWN. | — | Z one tab left (the tab row is a ring, measured 2026-11-17). |
| `PLAY_SEASON_GAME_FLYOUT` | **Not fully measured** (`todo`): the `20-MINUTE EXPERIENCE` flyout a `PLAY SEASON GAME` confirm opened **on PC-2** (M-2376, M-2380), whose rows include `PLAY THE MOMENT` and `PLAY FULL GAME`. Its full line list, arrival highlight and any way out were **not** captured, and the direct-exe route reached `GAME_PREGAME_READY` without it, so whether it is MMC-specific, first-play-only or profile-state is unknown. | PC-2 only (the frame is in its run dirs; no PC-1 capture) | **Nothing.** It presses no key, confirms no label and no walk may route through it; `boot-game` hands back at it. It exists so a stop names the flyout instead of an anonymous UNKNOWN. A dismissal may only be catalogued once its frame is read. |
| `HUB_GAMEDAY` | The GAMEDAY tab. Buttons from left to right: `WEEKLY RECAP` (after a played week), `ADVANCE WEEK`, `PLAY SEASON GAME`. The order changes between weeks. It is matched on `ADVANCE WEEK` or `PLAY SEASON GAME`, never on `MATCHUP`: the News Center ticker says "matchup" on every hub tab, and a blank Weekly Hub frame with the ticker on it classified here (2026-11-10), which sent the pilot one tab too far. Its header carries the week (`2026. WEEK N`) or the year-less postseason phase (`WILDCARD WEEK`). | `b8.png`, `e1.png` | Space on ADVANCE WEEK only, with the white border read on it first. Backspace opens the quit dialog. |
| `HUB_BYE` | The Weekly Hub on the user team's bye week: the tab row and `BYE WEEK`, with no matchup line and no week number anywhere. The same words are where the GAMEDAY tab's matchup line would be, so **the hub can open on GAMEDAY on a bye week** and still be on a bye — its frame then has no header either and classifies as `HUB_GAMEDAY`. | 2026-11-10; GAMEDAY case 2026-11-12 (check-d, M-0855) | No Space. Z to GAMEDAY, Backspace opens the quit dialog. The week is read from the save, never from this screen (the pilot infers week + 1 from the autosave the advance wrote). `_week_now` returns the bye stop from whichever tab the run opened on (`BYE WEEK` on any hub, or `HUB_BYE`), and steps the tab to read the Weekly Hub instead of `goto("HUB_WEEKLY")` — on a bye week that target does not exist, and chasing it ping-ponged 62 steps into `Stuck: goto HUB_WEEKLY timed out on HUB_BYE`. |
| `HUB_WEEKLY` | The WEEKLY HUB tab: the header `2026. WEEK 1 / VS BEARS (0-0-0)` and optional cards (matchup, upgrades, staff, roster decisions). In the postseason and offseason it keeps the tab row but usually draws no cards, so it is matched on the phase word instead — `WILDCARD`, `DIVISIONAL`, `CONFERENCE`, `PRO BOWL`, `SUPER BOWL`, `STAFF`, `RE-SIGN`, `FREE AGENCY`, `COMBINE`, `PRO DAY`, `DRAFT`, `UDFA`, `CUTDOWN`, `PRESEASON` (the highlighted `WEEKLY HUB` tab itself often OCRs as nothing). Its tab-row anchor is the wildcard `*ROS*ER*` (`*ROSTER*` until 2026-11-17, when one saved hub frame read the tab row as `MANAGE ROSIER`): with the WEEKLY HUB tab highlighted, Windows OCR reads `MANAGE ROSTER` as just `ROSTER` (2026-11-16, M-1790 — `quit` then spent three runs of 21 looks on a loaded hub it could not classify), and the wildcard covers `ROSTER`, `MANAGE ROSTER` and the glued `MANAGEROSTER`. It never shows the save name. **It also refuses the COACH CENTRAL and LEAGUE pages by their own menu words (2026-11-17, builder-42):** the tab-row anchor below is shared by every hub page, so `MY STAFF` / `STAFF PROGRESS` / `WEEKLY ABILITIES LOADOUT` / `STAFF ABILITIES` / `TRAINER ABILITIES` and `NFL STANDINGS` / `LEAGUE TRANSACTIONS` / `LEAGUE HISTORY` are in `none`; those pages are `HUB_OTHER`. | `b1.png`, `d1.png`; live 2026-11-17 (`data/pilot_runs/2026-11-17_2235_tier_t_verdict/steps/0148_HUB_WEEKLY.png` → `0149_HUB_ROSTER.png`) | No Space ever (cards are never opened). **Z to GAMEDAY; C one tab right to `HUB_ROSTER`** — measured on a fresh load (one `C`, one look, `proof/08_hub_roster_c_ring.png`), and the *only* `tab_next` edge the catalog plans (every other page keeps the Z walk). It is the very press M-1892 FINDING B measured double-registering after a live `SWITCH TO THIS CHARACTER`, so `Pilot.tab_refusal` gates it: a pilot that made the switch refuses to plan `HUB_ROSTER`/`ROSTER_LIST`/`INJURY_LIST` and sends no key (2026-11-18, builder-61). Tab for a savepoint. Q is forbidden here; it is allowed only on `HUB_WEEKLY_DRAFT_CARD`. The pilot reads the week from the header here. |
| `ADVANCE_LOCKED` | The `ADVANCE WEEK LOCKED / The Free Agent Frenzy event has 10 hours remaining` banner, drawn over **two page backgrounds**: the LIVE EVENT tab during 2026 free agency (`NFL COMBINE`, `TOP PROSPECTS`) and the STANDINGS page (`NFC SOUTH`, `VIEW STANDINGS`). It has **no button of its own** — the bottom bar reads `SELECT` and no captured frame carries an `OK` — and there is no `ADVANCE WEEK` to press. | 2026-11-10 (P2-02); two backgrounds measured 2026-12-01 (`p5loop3`, M-3245 B) | **No Space ever** (`never_select`; the old `OK` confirm was phantom). On the LIVE EVENT page **hold Escape** → `LIVE_EVENT_FRENZY_MODAL` → SIMULATE TO END OF FRENZY → `FREE_AGENCY_ENDED` → Space on `OK` → C to GAMEDAY, the measured clear (five hand clears, 2026-12-01). **Meeting the banner is itself a hand-back** (`jobs._clear_pending_live_event` stops on it before any key, naming the banner and the page): Escape is **not** measured on the standings background **or** over GAMEDAY, where the live page's edges used to send the walk, and four holds plus four tab presses per look cleared nothing over 240 and 316 frames (`p5loopd` stop_01-5/-6). **A banner met *inside* a walk is the same hand-back** (2026-12-01, M-3297 LOW-8): `_advance_once` gives `goto` a landing guard, so the banner the ADVANCE WEEK press itself raises is a stop on the first look that lands there, not four Escape holds and a timeout (`replay_locked_in_goto.py`); the reason names the page only when the frame's own words name it (`MY TEAM RANKINGS` → GAMEDAY, `NFC SOUTH`/`VIEW STANDINGS` → STANDINGS, `NFL COMBINE` → LIVE EVENT; 372 measured frames name none). |
| `FREE_AGENCY_ENDED` | `FREE AGENT FRENZY ENDED / … You can no longer negotiate with players` with one `OK`, drawn over the live-event page after the event is simulated. | 2026-11-10 (P2-02) | Space on `OK`, then C back to GAMEDAY. |
| `LIVE_EVENT_FRENZY_MODAL` | Holding **Escape** on the LIVE EVENT tab opens `ADVANCE FREE AGENT FRENZY / Currently on hour 1…` with `ADVANCE TO NEXT HOUR` (selected), `SIMULATE TO END OF FRENZY` and `CANCEL`. The same modal opens for the post-draft UDFA event. **The title is not a reliable anchor:** on all 324 frames of `p5loopd` stop_01-2 and 334 of stop_04, OCR dropped `FREE AGENT` and read `ADVANCE FRENZY`, so the screen is matched on its own button row `ADVANCE TO NEXT HOUR` (plus SIMULATE/CANCEL), on the `Currently on hour 1…` sentence, and on the short title — never on the title alone, and never with the board's words excluded, because the free-agent board shows *through* the modal (2026-12-01, M-3270 HIGH-2). It sits ahead of `LIVE_EVENT_FRENZY` in catalog order, so the board behind it can never win. `fuzzy_options: true` lets `border_highlight` fall back to unambiguous line similarity (`>= 0.75`, margin `>= 0.20` over other options) when OCR garbles an option row (e.g. `ADVANCE TO NEXT HOIn` on `P5SH3/stop_01-4`). | 2026-11-10 (P2-02, JR); misread title measured 2026-12-01 | Down onto SIMULATE TO END OF FRENZY and Space — never ADVANCE TO NEXT HOUR. Windows OCR drops the `END` (`SIMULATE TO OF FRENZY`) and sometimes `TO END OF` too (only `SIMULATE FRENZY`, 2026-11-10 p2g stop 4), so the screen and the label are matched on the single word `SIMULATE`; that word keeps **its own OCR box** on the misread frames, which is what the border read and the confirm need. `unreadable_selection: stop` turns a border that will not read into one re-read and a hand-back instead of twelve blind Downs. |
| `LIVE_EVENT_FRENZY` | The LIVE EVENT tab, one tab left of GAMEDAY: a free-agent contract board (`SAL*RY*` + `OVERVIEW` — Windows OCR reads `SALÄRY OVERVIEW` on `P5SH3/stop_04`, `DESIRED YEARS`, `any: ["NEGOTIATE CONTRACT", "NEGO*"]` so ended pages with an unread `0 HRS` do not match here). A live event takes the focus on load, so a franchise opened during one lands here rather than on GAMEDAY. Its header carries the event's own headline (`FREE AGENT FRENZY` / `FREE AGENT FRENZ`), the hours left (`IO HRS` = 10, `OHRS` = 0 once it has ended) and, live, the `ADVANCE HOUR` button. | 2026-11-10 (P2-02); the `0 HRS` page is its own entry 2026-12-01 (`p5loopd` quit3) | No Space ever (every contract is Mu's). Hold Escape to open `LIVE_EVENT_FRENZY_MODAL`. **No tab exit at all** (2026-12-01, M-3270 HIGH-1a): `tab_prev`/`tab_next` gave `goto ADVANCE_MENU` a one-hop route to GAMEDAY that beat the modal's two and pressed ADVANCE WEEK on a live week (the `ADVANCE WEEK LOCKED` banner over GAMEDAY, 240 and 316 frames). Nothing leaves a live event but the modal. The **0-hour** page the tab becomes after the event is the separate entry `LIVE_EVENT_PAGE_ENDED` below, which does carry its two measured tab exits. **Empty pool while hours remain (2026-12-09, `WNDW` stop_08):** the frenzy can empty with hours still on the clock (`10 HRS REMAINING` beside the footer's `FREE AGENT FRENZY / ADVANCE HOUR`). On the CPU RapidOCR backend the pilot now defaults to (`MU_PILOT_OCR=cpu`) that page's panel row reads `SEASON` + `RATINGS`, never `SEASON HEALTH` as one phrase, so the empty-pool anchor missed, the page fell through to `HUB_WEEKLY` (its tab row is on screen) and `goto LIVE_EVENT_FRENZY` oscillated between `HUB_GAMEDAY` and `HUB_WEEKLY` until `advance` handed back. The entry now also accepts `NO PLAYERS AVAILABLE` + `FREE AGENT FRENZY` + `ADVANCE HOUR` (the footer's live-event control, which no non-frenzy `No Players Available` screen carries), so the live page keeps its modal exit and `SIMULATE` skip. |
| `LIVE_EVENT_PAGE_ENDED` | The LIVE EVENT tab **after** the event has ended: the same board (`SALARY OVERVIEW`, `DESIRED YEARS`) under the tab's headline, with **`OHRS`** where the live page reads `IO HRS`/`10 HRS`. It is where the clear lands: after OK on `FREE AGENCY ENDED` the game returns to this tab, not to GAMEDAY (`p5loopd/week_01-48` 0030 → 0031, `stop_03-5` 0025 → 0026), and a loaded save during the post-event week opens on it (`quit2`, `quit3`, `2026-12-01_064643_quit`, `071036_quit`). 900 frames in 9 runs. | 2026-12-01 (M-3297 NEW-HIGH-1; the frames were already on disk — `p5loopd` stop_01-3 309 frames, `063809_quit` 292 — M-3298) | No Space ever (`never_select`; the board's rows are Mu's). **C (`tab_next`) → GAMEDAY** (week_01-48 0031 → 0033, stop_03-5 0026 → 0028, quit2, quit3, `071036_quit`) and **Z (`tab_prev`) → the OPTIONS page** (`064643_quit` 0001 → 0003). Holding Escape opens nothing here: 309 and 292 frames spent four holds per look. |
| `DRAFT_HUB` | Draft week: the GAMEDAY and WEEKLY HUB tabs are replaced by a `DRAFT` tab next to MANAGE ROSTER, holding the NFL DRAFT logo and one `START THE NFL DRAFT` button (JR). | 2026-11-10 (P2-02) | Space on START THE NFL DRAFT. |
| `DRAFT_LAUNCH` | After START THE NFL DRAFT: `START DRAFTING` (selected) and `SIMULATE DRAFT`. Simming the draft is the only way past the stage. | 2026-11-10 (P2-02, JR) | One Down, prove the border left START DRAFTING, then Space on SIMULATE DRAFT — the whole draft runs and the game lands on the recap stop by itself (no ADVANCE WEEK). Mu plans its picks at DRAFT without writing them and overrides Madden's simulated draft at RECAP_UDFA via `redraft` (M-3557). OCR reads the button as `SIMULATEDRAFT`, so it is found by position, not by name. |
| `HUB_WEEKLY_DRAFT_CARD` | Week 1's Weekly Hub with the draft-class card selected: `WHICH ROOKIES WILL WE SEE IN APRIL'S DRAFT?` over `Choose the type of draft class you want to use for this season`, footer HOLD TO DELEGATE. Madden refuses to advance the week until it is delegated. It is matched on the card's own `DRAFT CLASS` line: the headline is not stable OCR — 2026-11-10 (p2g) it read `ICHR OKIES / ILL WE SEE IN`, a ROOKIES match missed the card and the advance was refused. | 2026-11-10 (P2-01, p2g) | **The exit is the hold alone** (JR, 2026-11-30; M-3194/M-3195): the card opens on its only option (`options: [DRAFT]`, `default: DRAFT`), so the `highlight DRAFT` step that used to precede the hold could only press a nav key — it moved the selection, re-classified the frame as `HUB_WEEKLY` and ended a run, twice on 2026-11-29/30. **Hold Q** about 1.2 s. Space is never pressed here. A card that is merely *on screen* is not guaranteed to be the focused item: of the 161 saved card frames in `data/pilot_runs` (every one with its PNG), 130 carry the footer in the capture and **123 of those show its `HOLD TO DELEGATE` prompt; 7 do not** — all 2026-11-10 (`manual-delegate` 0001/0012, `122259_launch` 0003-0005, `165113_quit` 0001-0002), and the missing prompt is not one fact: `165113_quit` 0001/0002 put the ring on the neighbouring `IS A STAFF SHAKE UP COMING?` card and `122259_launch` 0003/0004 on a `PRACTICE AVAILABLE` card, `manual-delegate` 0001 shows no ring, and `122259_launch` 0005 and `manual-delegate` 0012 show the draft card itself focused with the `Delegate` result under it, so the prompt was simply not OCR'd after the hold — a card merely on screen is not guaranteed to be focused, but a missing footer prompt is not proof of another card either; so if a hold leaves the card and the advance is refused, hand back for JR rather than pressing Left/Right. |
| `ACCOUNT_ERROR` | The MMC mod warning Madden draws at launch: `ACCOUNT ERROR / Mods require being offline. You won't be able to sign in or access modes like Superstar/Online Dynasty while modding. Enjoy!! -MMC/CFMC`, one focused `OK` button, over the MADDEN 27 splash. | 2026-11-10 (p2-weekly) | Space takes OK (JR) and the title screen follows. Listed before `TITLE_SCREEN`, whose MADDEN logo shows behind it; the frame's own capture is `data/tuning/seasons/p2h/week_01/release/steps/0018_UNKNOWN.png`. It held the P2-10 proof's first advance for two minutes while it was uncatalogued, so every later run dismisses it now. |
| `TITLE_SCREEN` | EA SPORTS / MADDEN NFL title with PRESS ANY BUTTON. The button sits below the captured client area, so the screen is matched on the MADDEN logo with every menu word excluded, plus a quarter word, `KICKOFF` or a play-call label — a live field carries the MADDEN watermark over its scorebug, and without those exclusions it read as the title (F12). `SIMULATING` and `ADVANCING` are excluded too, so a hub under the sim overlay is not the title. **A second recorded reading (2026-11-17, §3.1):** on some frames Windows OCR reads none of the MADDEN word at all — the EA SPORTS roundel reads `SPORTS` and the prompt reads `PRESS ANY BUTTON`/`PRESS BUTTON` (`2026-11-10_013439_sim-season/steps/0001_TITLE_SCREEN.png`, the first frame of one of the twelve 21-look runs). That is the same screen, so it is the same catalog entry, not a second name: an `also` reading (`*SPORTS*` + the prompt) that still obeys this screen's `none` list, and `confirm_needs` still demands the prompt before any key. 6 saved looks in the 8,944-look corpus change class, and no other frame does. | 2026-11-10 (P2-01); F12 2026-11-12; OVERLAY 2026-11-13; SPORTS reading 2026-11-17 | One Space on PRESS ANY BUTTON, through `confirm_on`, and only when the frame carries that prompt (or `PROFILE UNAVAILABLE`): a frame matching on the logo alone belongs to a load screen, not the title, and gets no key. |
| `FRANCHISE_LANDING` | The Franchise mode page: `CONTINUE` (selected; resumes the last-played save), `CREATE / LOAD`, `SEARCH`. **On a one-mode menu pack (Mu Franchise Only) this is the whole main menu**: the rail holds only FRANCHISE, the panel is drawn inline, the LAST PLAYED / AUTHENTIC / PERSONA ENGINE / ONLINE LEAGUES strip stays, and Back opens `EXIT_MADDEN` (live 2026-11-11 on Mu Test). | 2026-11-10 (P2-01); one-mode menu 2026-11-11 (pilot-menu) | Right to `CREATE / LOAD` then Space, which opens CURRENT FRANCHISES. CONTINUE is never confirmed. Back is never pressed on it: that opens `EXIT_MADDEN`. |
| `MAIN_MENU` | Madden's PC main menu mode rail. Its mode page (FRANCHISE) is `FRANCHISE_LANDING`. Mu Franchise Only removes every other mode, so that pack never shows this screen — its main menu is `FRANCHISE_LANDING`. | G0 2026-11-01 | Only Franchise may be confirmed; other modes are not authorized. |

The in-game screens below were measured by spike S-1 on 2026-11-12 (`data/spikes/20261112-1410-game-start-halftime/report.md`) and are driven by `watch-game` alone:

| Screen | What it is | Spike screenshots | What the pilot may do |
|---|---|---|---|
| `GAME_PREGAME_PIVOT` | The full-screen pregame matchup card a `PLAY SEASON GAME` confirm opens: both logos, AWAY/HOME, OVR, key players, the stadium. Its only control is a SELECT hint that does not OCR as a line. It is matched on `OVR` plus `BACK`. | S-1 2026-11-12 | `watch-game` presses Space once (SELECT). No confirm label exists on it. **No exit is catalogued (2026-11-18, builder-64, audit-codex M-2000 on `a3d5f0da`):** one Back off this card measured on 2026-11-12 (`p4-03-ebx`) went to `HUB_GAMEDAY`, but the same card is the primetime presentation and one Back from it on 2026-11-16 made Madden sim week 4 in memory (M-1801) — OCR reading the footer is not evidence of a different card, so `plan` has no route off it and `goto` stops with zero keys. A `boot-game` hand-over on the card is left by hand (close the game); no route that is leaving ever presses Space here. A capture whose OCR does not read `BACK` is `GAME_PREGAME_PRIMETIME`, below. |
| `GAME_PREGAME_PRIMETIME` | The **same** pregame presentation card, catalogued for the frames where Windows OCR reads none of its chrome: the Sunday Night Primetime match-up (`AWAY OVR 85 DETROIT LIONS` vs `CAROLINA PANTHERS OVR 80`), a `SUNDAY NIGHT PRIMETIME` plaque, a loading glyph and a `SELECT / BACK` footer. Neither the plaque nor the footer labels are ordinary text: on the 2026-11-16 frame OCR read only the top player ribbons, `OVR`, `85 Lions` and `PANTHERS 80`, so the pivot's `OVR` + `BACK` anchor could not match and the card read UNKNOWN while the game sat on it for over three minutes (M-1801). Its anchor is the pivot's evidence without `BACK`: `OVR` present, `BACK` absent, and every hub and in-game word excluded. Over all 8,870 saved looks in `data/pilot_runs` it fits exactly the 38 card frames (36 that had read UNKNOWN, plus 2 the title screen's `*MADDEN*` wildcard had claimed off the plaque logo) and no other frame. | 2026-11-16 (`data/pilot_runs/2026-11-16_140831_boot-game/steps/0065_UNKNOWN.png`) | Space once, the same unlabelled SELECT as the pivot: `jobs._open_game` presses it and continues to READY, so `boot-game --to pregame/--to kickoff` and `watch-game` all pass through it. `BACK` is the card's only other control and it is **not a safe way out**: on 2026-11-16 one Back from this card made Madden sim week 4 in memory (the hub came back `WEEK 5 / BYE`, `L 34-15`) and wrote nothing to disk (M-1801), so a run that finds itself here mid-game closes Madden rather than quitting. **PC-2 measured the same one-word anchor claiming two other screens (2026-11-20/21, board M-2405/M-2411/M-2449):** a roster page whose `OVR` column OCRs as a bare `OVR` and a player card that shows an OVR read as this card. `none` therefore also carries `PLAYER NAME`, `SAVINGS`, `PENALTY`, `MORALE`, `MINDSET`, `OVERVIEW`, `PERSONA`, `GOALS`, `PLAYER PROFILE` and `PROGRESSION HISTORY`; replayed over PC-2's 1,277 saved looks it moves those frames to `UNKNOWN`/`PLAYER_CARD` and no other frame. **The `Search`-footer roster page that PC-2's build draws is now honestly `UNKNOWN`** — it still needs its own entry, and the card-rail HIGH (audit-c1 M-2438) must be fixed before any unattended walk presses a rail row there. **No exit is catalogued from either reading (2026-11-18, builder-64, audit-codex M-2000 on `a3d5f0da`):** `plan` has no route off the card and `goto` stops with zero keys. **First live pass since it was catalogued (2026-11-16 16:14, `data/pilot_runs/2026-11-16_161242_boot-game`):** `boot-game --save CAREER-TUNE-BOOTA --to kickoff --timeout 180 --launch-timeout 600` walked GAMEDAY → PLAY SEASON GAME → this card (5.0 s, its SELECT pressed) → READY and stopped on the first opening-graphics frame **18.4 s after READY** against the 120 s `BOOT_INTRO_TIMEOUT`, `football_key: none` (D29 Q2). The card's OCR that time read `BACK` too, so it classified `GAME_PREGAME_PIVOT`; the reading this row is for is the one where it does not. |
| `GAME_PREGAME_READY` | The team-readiness screen: `READY` (highlighted), `VIEW SUPERSTAR X-FACTORS`, `ADVANCED SETTINGS`, `EDIT UNIFORMS`. | S-1 2026-11-12 | Space on READY, through `confirm_on`. Backspace backs out onto the pregame card **once** and presses nothing else (measured 2026-11-12, `p4-03-ebx`, `data/pilot_runs/2026-11-12_232656_quit`) — and that is where it ends: the card has no exit (2026-11-18, builder-64), because its own Back is the press that sims a week in memory. A `boot-game` hand-over is therefore left by hand, not by `quit`. |
| `GAME_KICKOFF` | The **kicking** team's kickoff pre-snap screen: the kicker with an aim arc and a KICKOFF panel (`DEEP KICK`, `PLACEMENT`, `POWER SQUIB`, `Choose`). The kick is a **~1.5 s Space hold**, not a tap (JR). Enter is forbidden. This view is never assumed: it needs one of its own kick controls. | S-1 2026-11-12 | `watch-game` holds Space 1.5 s. |
| `GAME_KICKOFF_RECEIVE` | The **receiving** team's kickoff: `KICKOFF` as its own banner line over the scorebug (`1st 11:00`), players downfield, no kick panel. Measured 2026-11-12: the CPU kicks and Madden advances to the offensive play call on its own, with **no agent key**. Matched with `line_is: KICKOFF` so a later `(…) KICKOFF ON CHI 35` ticker is not this state, and with no player surname as an anchor. | Live 2026-11-12 (`live-F8.md`) | No key at all. `watch-game` verifies the scorebug clock and waits for `GAME_PLAY_CALL`; a `--to kickoff` run stops because no kicking view exists to record. |
| `GAME_PLAY_CALL` | The offensive play call a super-sim Back returns to: `COACH SUGGESTIONS` with `PLAYSHEETS` / `FORMATION` / `CONCEPT` / `PERSONNEL GROUP` tabs. Not the pause menu and not an implicit state for any UNKNOWN/referee/video frame. | Live 2026-11-12 (`live-F10.md`) | Nothing is confirmed. The quit route presses Escape and verifies `PAUSE_MENU` before QUIT GAME; the halftime route re-reads the Q2 clock here before the one allowed last snap. |
| `PAUSE_MENU` | Escape's pause menu. The catalog lists the rows it can contain (`RESUME`, `INSTANT REPLAY`, `VIEW HIGHLIGHTS`, `CALL TIMEOUT`, `CHALLENGE PLAY`, `SUPER`/`SUPER SIM`, `CELEBRATIONS`, `STATS`, `COACHING`, `OPTIONS`, `QUIT GAME`), but the measured live screen had **9 rows**: `RESUME`, `CALL TIMEOUT`, `CHALLENGE PLAY` (locked), `SUPER SIM`, `CELEBRATIONS` (selected), `STATS`, `COACHING`, `OPTIONS`, `QUIT GAME`. Selecting `QUIT GAME` expands the tooltip **"Any unsaved progress will be lost."** — that tooltip is still this screen and is **not** a confirmation modal. Navigation reads the rows actually on the frame and the row actually selected from the image; `SUPER` and `SUPER SIM` are the same row. | S-1 2026-11-12; live 2026-11-12 (`live-F11.md`) | Space on RESUME or SUPER. `QUIT GAME` is never in `confirm_ok`: `watch-game` lifts it through the pilot's policy for its own run only, on a `TUNE-*` clone. A selection that cannot be read stops before Space. |
| `SUPERSIM_MENU` | The supersim screen: `CUSTOM PLAY OPTIONS`, `JUMP TO NEXT PLAY`, `JUMP FORWARD`, with `SELECT`, `SPEED: FAST`, `BACK` under them and the play history on the right. Measured 2026-11-12: its selection is a white **outline** around the selected row; Windows OCR truncated the selected `JUMP TO NEXT PLAY` to `JUMP TO NEXT`, so the catalog carries that one measured alias. **Backspace returns to the offensive play call (`GAME_PLAY_CALL`), not the pause menu.** | S-1 2026-11-12; live 2026-11-12 (`live-F9.md`, `live-F10.md`) | Space on JUMP TO NEXT PLAY or JUMP FORWARD only with that row verified inside the outline; the truncated selected row is never credited to `JUMP FORWARD`. |
| `SUPERSIM_JUMP_FORWARD` | JUMP FORWARD's short menu: `CHANGE OF POSSESSION` (one drive, ~2 min of clock), `NEXT QUARTER` (stops at the next quarter start), `END OF GAME`. | S-1 2026-11-12 | Space on CHANGE OF POSSESSION or NEXT QUARTER. END OF GAME is not allowed. |
| `QUIT_GAME_CONFIRM` | The dialog the pause menu's QUIT GAME opens. **Measured 2026-11-12:** heading `EXIT GAME`, question `Are you sure you want to exit the game?`, rows `YES - EXIT TO DESKTOP`, `YES - EXIT TO MENU`, `NO` (selected default; `NO` is entirely absent from OCR). Its own heading/question is the discriminator, so the pause tooltip is not this screen. `quit_guard` keeps it `TUNE-*` only; **only `YES - EXIT TO MENU` may be confirmed**, `EXIT TO DESKTOP` and `NO` never. The filled `NO` row is below the `MENU` text and must never authorize it; the guard moves and re-reads the selection instead. The landing after `EXIT TO MENU` is still unmeasured, so the catalog has no exit and `watch-game` reports where it lands (and finishes a hub with the normal TUNE quit). | Live 2026-11-12 (`live-F11.md`, `live_quit_once/steps/0002_UNKNOWN.*`) | `watch-game` only, through its own policy. |

The spike folder also holds frames that aren't separate catalog screens: `b2`, `b4`, `b7`, `c2`, `c3`, `c5`, `c6`, `look2`–`look4` and `nav`.

## 3.1 Frames that are recognised but are not screens (`catalog["unknowns"]`)

`data/pilot_runs` held **12 runs whose only stop was `unrecognised screen for 21 looks`** — the
largest single failure class in the pilot (board M-1842, M-1843). Replaying every saved look
(**8,944** looks on 2026-11-17) through today's catalog answers most of it: **9 of the 12 runs
classify completely now** (297 looks between them; 24 frames are still UNKNOWN) on work that had
already landed — builder-27's `*ROSTER*` hub anchor and `GAME_PREGAME_PRIMETIME`, the `ADVANCE_MENU`,
`ACCOUNT_ERROR` and `*MADDEN*` title entries — and this batch adds the title's `SPORTS` reading,
which takes `2026-11-10_013439`'s first look back to `TITLE_SCREEN`. What is left (013439's two load
frames, 014233's 21 and 022212's one) is not a menu at all — it is a load — so cataloguing it as a
screen would be wrong: a load frame takes no key, and calling a load the title is how the pilot
would start pressing on a picture that is still streaming. Those frames get a **signature**
instead: `classify()` still
answers `UNKNOWN`, nothing can press on them, and `screens.unknown_signature()` names the frame so
a stop, `stop.json`, `handback.json` and `result.json` say *what* it was:

```
MADDEN_LOAD_ART did not clear after 120s (its catalogued wait is 120s): the frame is still not a
screen, so nothing was pressed [MADDEN_LOAD_ART: the MADDEN/EA SPORTS load art with no prompt; it is
a load, not a menu — if it stays on screen the load hung]
```

Each known-unknown also carries a **`policy`**: `handback` stops the run on sight, and `wait`
gives the frame its own `max_s` seconds before the stop instead of the 20-look budget. One entry may
also carry **`back_on_timeout: true`** (2026-11-30, M-3115): when its `max_s` runs out, the pilot
spends one Back and the caller reads where it landed — bounded to one Back per screen per run, and
refused while a confirming Space's block is up (`_back_cleared`) so a post-confirm transition never
takes one; `no_back_recovery: true` on any screen or unknown turns it off. Every stop on
an UNKNOWN frame gains `unknown_signature` and `unknown_reason` in `stop.json` either way, and an
unrecognised frame with **no** signature follows the frozen rule (§5.7). The signatures, in
precedence order:

| Signature | What the frame is | Where it was measured | What the pilot does |
|---|---|---|---|
| `MAIN_MENU_OTHER_MODE` | The main menu on a panel that is not Franchise: Online H2H's `RANKED PLAY A FRIEND` page, or a rail whose `FRANCHISE` word OCR read as `RANCHISE`. A rail whose words a foreign window covers reads like this and **stays** this signature: that is what the fatigue run's `0007` is (a console window, `mu-harness-b83-…\MmcHarness.exe`, over the middle of the menu; `FRA`/`AUTHE` are the visible halves of FRANCHISE and AUTHENTIC), and the pilot is right to stop there rather than press keys with a window over the game (M-4900 was corrected by audit-cp M-4901; the harness tests that opened that window are the cause, and a saved frame must keep refusing). | `2026-11-10_195622_quit/steps/0001_UNKNOWN.png`; `2026-11-13_192710_launch/steps/0005_UNKNOWN.png` | Nothing. Franchise is the only authorized mode; `wait_menu` stops on the landing page, never on these panels. |
| `LAUNCHER_CONSOLE` | The launcher's own console window (`Handling LCUs…`, `Launching game now…`, `This window will stay open until you close the game.`), captured before Madden's window existed. Not Madden at all. | `2026-11-11_pilot-menu_capture/steps/0001_UNKNOWN.png` (120 looks) | Nothing — this is a launch/focus problem, and the hand-back now says so. |
| `PREPARING_GAME` | EA's `PREPARING GAME / COMPLETED` key art with the Frostbite/NFLPA health warning. The launcher's, not the game's. | `2026-11-13_150621_launch/steps/0003_UNKNOWN.png` (96) | Nothing; the launch waits it out. |
| `NEWS_LOAD` | The MADDEN 27 loading screen with the franchise News Center ticker (`BREAKING NEWS!`, a headline, a weekday). | `2026-11-10_015728_sim-season/steps/0008_UNKNOWN.png` (66) | Nothing: a load. The same ticker sits on every hub, so the hub words are excluded and a hub is never this. |
| `SIM_ADVANCING` | The sim progress overlay: `Simulating <year> <stage> …` / `ADVANCING TO NEXT WEEK` (OCR also reads only `… / NEXT WEEK`). Drawn over the hub while a week, draft or stage simulates. | `2026-11-10_022212_sim-season/steps/0023_UNKNOWN.png` — the one frame left in the 12 runs (147 looks) | Nothing. It clears when the sim ends; a frame that still reads GAMEDAY/`*ROSTER*` is a hub under it and stays a hub. |
| `PROBE_OVERLAY` | The presentation mod's `MU CHANNEL STARTUP PROBE` debug overlay over the live HUD (`CurrentTheme / WeekType / CalendarYear / CBS layout flag / …`), on the frames where its own text also garbled. | `2026-11-13_halftime-capture-2/drive/steps/0001_UNKNOWN.png` (76) | Nothing: the overlay is the mod's. A recognised in-game screen under the same overlay keeps its own name. |
| `PRACTICE_TYPE` | The week's `PRACTICE TYPE` chooser (`NORMAL`, `OFFENSE ONLY`, `KICK OFF`). A real menu, but a staff decision no job takes. | `2026-11-10_143053_quit/steps/0001_PRACTICE_TYPE.png` (2) | **One Back when its 30 s wait runs out** (JR 2026-11-30, M-3115: Back returns to the weekly hub), then the caller reads a hub before the week walk resumes. If a route ever needs it, it becomes an entry with `never_select`, like `ROSTER_DECISION_PROMPT`. |
| `OPENING_GRAPHICS` | The post-READY intro: the stadium card, the team intro, the coach/player cards. | `2026-11-12_234514_boot-game/steps/0027_UNKNOWN.png`, `0039_UNKNOWN.png` (17) | Nothing — and it is UNKNOWN **on purpose**: `boot-game --to kickoff` stops on the first opening-graphics frame (D29 Q2) and `watch-game` presses nothing during the intro. The signature only makes a timeout there readable. |
| `DESKTOP_WINDOW` | Another window's text (`NEXT BOARD TASK`, `SHOW DESKTOP`), captured while Madden was minimised or not the window the driver read. | `2026-11-10_165906_quit/steps/0005_UNKNOWN.png` (5) | Nothing: a focus/driver problem, not a screen. |
| `MADDEN_LOAD_ART` | The MADDEN/EA SPORTS load art with **no** prompt and no menu — `SPORTS` (or a glued `MADDEN`) alone. | `2026-11-10_014233_sim-season/steps/0003_UNKNOWN.png` … `0023_UNKNOWN.png`: **21 looks, 73 s, then Unknown** (128 looks); `2026-11-17_2235_tier_t_verdict/steps/0179_UNKNOWN.png`: the same art drawn while the player card re-opens out of `DONE EDITING`, on the frame whose OCR split the roundel into `FAS PORTS` (builder-61, 2026-11-18 — a standalone `PORTS` token is that reading, and two older loads carry it too) | Nothing: a load, and when it stays on screen the load hung — which is what the stop now says. Deliberately not an entry: a live field frame also carries an `EASPORTS` watermark, and a logo frame that reads like the title is exactly what `TITLE_SCREEN`'s `none` list keeps a key off. |
| `EA_PROFILE_LOAD` | The same MADDEN 27 boot/load art on the frames whose OCR reads none of the art and only the EA profile bar: `PROFILE UNAVAILABLE` alone, or with that bar's `SELECT HELP` / `SIGN IN TO EA`. | `2026-11-12_210534_boot-game/steps/0026_UNKNOWN.png`, `2026-11-12_231400_boot-game/steps/0025_UNKNOWN.png`, `2026-11-16_135843_boot-game/steps/0015_UNKNOWN.png` (3 looks) | Nothing: a load. Deliberately **not** a `TITLE_SCREEN` reading — the title's `confirm_needs` accepts `PROFILE UNAVAILABLE`, so a title reading would let one Space be pressed on a load (audit-11 LV2), and every hub carries that footer too. A hub whose anchors all failed keeps `MENU_FRAGMENT`. |
| `MENU_FRAGMENT` | A menu frame whose own labels did not OCR — usually just its `BACK` footer. | `2026-11-10_175542_quit/steps/0005_UNKNOWN.png` (51) | Nothing: there is nothing to act on and no route may start from it. |
| `FRANCHISE_PATCHING_PROGRESS` | The `FRANCHISE PATCHING / Patching the offline Franchise save file, please wait..` line over the MADDEN load art, on a clone older than game build 3487906 (the first load patches the save). `FAS PORTS` is the same split roundel as `MADDEN_LOAD_ART`, but that entry's `none` list carries `FRANCHISE` by design, so this frame has its own signature. | `2026-11-20_083743_sim-season/steps/0013_UNKNOWN.json` (35 looks, 120 s) and 10 saved looks in the corpus | Nothing: a load. The `FRANCHISE PATCHING SUCCESS` modal that follows on some clones is a **screen** (`FRANCHISE_PATCHING_SUCCESS`) and takes its own one Space. |
| `BLANK_FRAME` | No OCR words **and** no lines, after `look`'s own two re-captures: a fade, a black transition, or a dead window. | 127 looks across the corpus | Nothing. Checked last, and it never shadows a frame that carries any text. |

**What each signature's `policy` does.** `wait` lets a frame that clears by itself have its measured
time, and names the frame if it does not; it presses nothing **unless the entry sets
`back_on_timeout`**, in which case its `max_s` running out spends one Back (2026-11-30, M-3115) —
`PRACTICE_TYPE` is the only entry that does, and Back there lands on the weekly hub. `handback`
stops at once, because waiting cannot help: a launcher console, another window's text, or a
main-menu panel that is not Franchise needs a person, not 120 s of a run.

| Signature | `policy` | `max_s` | Why |
|---|---|---|---|
| `MAIN_MENU_OTHER_MODE` | `handback` | — | The only authorized mode is Franchise; a person must pick it. |
| `LAUNCHER_CONSOLE` | `handback` | — | Not Madden at all: the launch or the focus went wrong. |
| `DESKTOP_WINDOW` | `handback` | — | Not Madden at all: the driver read another window. |
| `PREPARING_GAME` | `wait` | 120 | EA's own key art before the game's window exists. |
| `NEWS_LOAD` | `wait` | 120 | The franchise load's News Center ticker, about 25 s healthy. |
| `SIM_ADVANCING` | `wait` | 120 | A week sim is under 20 s; a draft or stage sim is longer. |
| `OPENING_GRAPHICS` | `wait` | 120 | The ~61 s post-READY intro measured 2026-11-13. |
| `MADDEN_LOAD_ART` | `wait` | 120 | A load; if it stays, the load hung (§5.7's stall names it). |
| `EA_PROFILE_LOAD` | `wait` | 120 | The same boot art with only the EA profile bar readable. |
| `FRANCHISE_PATCHING_PROGRESS` | `wait` | 120 | An older clone patching its save on first load. |
| `PROBE_OVERLAY` | `wait` | 30 | The mod's debug overlay; a recognised screen under it names itself. |
| `MENU_FRAGMENT` | `wait` | 30 | A menu whose chrome failed to OCR: it either redraws or the run is stuck. |
| `BLANK_FRAME` | `wait` | 30 | A fade or a dead window; a black screen is not worth a load's time. |
| `PRACTICE_TYPE` | `wait` | 30 | A real menu, but a staff decision no job takes; `back_on_timeout` spends one Back (Back returns to the weekly hub, JR 2026-11-30). |

The two groups follow the plan's own split: **120 s for loads** and **30 s for
`MENU_FRAGMENT`/`BLANK_FRAME`/`PROBE_OVERLAY`**, plus `PRACTICE_TYPE` at 30 s because it is a menu
no job presses, not a load. `jobs.wait_menu`'s `--load-stall` keeps its own timer and its own
evidence (§5.7): while it is watching, a `wait` entry's `max_s` does not preempt it.

**`back_on_timeout`: one Back for a known-unknown that will not clear.** `PRACTICE_TYPE` carries it
(JR 2026-11-30, relayed in M-3115). When its 30 s wait runs out, `look` spends **one** Back through
the ordinary `press` and returns, without a nested look — the caller's next look reads where it
landed, and a frame that still reads `PRACTICE_TYPE` after the Back gets its clock restarted and then
stops at the second timeout (one recovery per screen per run). The press is refused while a
confirming Space's block is up (`_back_cleared`), so the transition right after a Space never takes
one; every spend is on `Pilot.back_recoveries`, which `stop.json` and `result.json` carry. The
`ADVANCE_MENU` exception below is the only Back allowed after a confirm, because JR ruled it so.

**`ADVANCE_MENU`'s stuck FORCE ADVANCE flyout: one Back, then read the week.** JR 2026-11-30
(relayed in M-3116, "choose option (b)"). The live stop came from `jobs.wait_known`
(`waited 90s for the end of FORCE ADVANCE, still on ADVANCE_MENU`), not from `Pilot.wait_for`. At
that timeout `wait_known` spends one Back and looks again; a screen in its own list is returned, and
anything else stops naming both. `jobs._sim_one_week` then reads the week from the hub the Back
reached, **before anything else**:

- **same week** — the advance did not run: retry it **once** (re-open ADVANCE WEEK, re-pin FORCE
  ADVANCE, Space);
- **next week** — the advance ran late: carry on as a completed advance, and never press a second
  FORCE ADVANCE;
- **no hub reached, or the retry stalls again** — hand back as before.

The Back, both week reads and the branch taken ride `back_recoveries` and `week_recoveries` on
`result.json` and on `handback.json` (M-3137 N5: the hand-back deletes `stop.json`, so the payload
holds them), and `week_recoveries` rides `step_state.json` so a stepped run keeps them across calls.
**One Back and one retry per run**, not per stalled week: the one-recovery-per-screen rule refuses a
second Back on `ADVANCE_MENU`, and the stepped state carries that limit across `step-do` calls, so a
second stalled week hands back (M-3137 L1). **Only a distinct week is comparable** (M-3137 N1): a
regular-season `WEEK n` or a postseason round, never a preseason week or an offseason stage, both of
which `read_header` reads with `week: None` — two of them are "can't tell", and that hands back with
both reads on the receipt rather than pressing a second FORCE ADVANCE. **A round counts only when the
header line says it** (audit-cp M-3157 R2/(c)): on a frame that carries a line which is only a year-less
`WEEK n`, a bare round word is a news card, not the header — the live week-18 hub's card says `WILDCARD`
beside its own `WEEK 18`, and reading that as the round made a week-18 late sim look like the
`WILDCARD WEEK` hub — so only `<ROUND> WEEK` (or the year form) names the round there. The line is
anchored whole on purpose: a news ticker that merely mentions "Week 18 Top Performer" is not a week
line, so the real WILDCARD-week hub (which carries that ticker) keeps its read. Over the 15,578
saved looks the rule changes **11** reads against the parent: the 7 week-18 frames now read nothing
and 4 CUT DAY tiles no longer read `DRAFT`; no other frame changes (M-3166 N-1). A same-week
retry also needs the autosave's own mtime/size **unchanged** since before the first Space: a save that
moved under the flyout carries on as a late sim and never presses again (audit-cp M-3150).
**No fingerprint, or a stamp that cannot be read, is "can't tell"** and hands back — the OCR read
alone never licenses a second press (M-3157 (a), R4) — and the save and the hub are re-read over a
short settle (two polls) before the retry, so a hub caught mid-repaint carries on instead of
pressing again (R6). The stepped `sim-chunk week` opens on `ADVANCE_MENU`, whose cards cannot name
the week, so it passes the session save's own stamp (M-3157 (b)) and reads no before-week off that
menu: a Back spent there hands back (N3). An unreadable week before or
after the Back, or a Back that lands on anything but a weekly hub, also hands back (N2–N4); and a
screen whose entry names `back_to` (`PRACTICE_TYPE` → `HUB_WEEKLY`, JR M-3115) must be followed by a
look that reads a weekly hub before anything else is pressed — the pending hub rides
`step_state.json` like the recoveries, so a fresh Pilot per `step-do` keeps it (M-3157 L2).

**`unknown_back`: one Back for a frozen frame.** A screen's entry may carry
`"unknown_back": true` when **its own `back` exit is already in the catalog** and Back has been
measured as leaving it for a known parent. When the frame *after* such a screen freezes as
unrecognised, `look` may ask for exactly one Back — and only inside `goto`, `jobs.wait_known` or
`jobs.wait_menu` (`Pilot.recovering()`), which press it through the ordinary `press` (so
`forbidden_keys` still applies) and re-read. Every other look stops instead, and one frozen frame
never gets a second Back. The marked screens, chosen from §4's routes: `ROSTER_LIST`, `INJURY_LIST`,
`PLAYER_CARD` (back to a list), `USER_TEAMS`, `USER_TEAM_ACTIONS` (back to OPTIONS / the list),
`WEEKLY_RECAP` (out of the video), `ADVANCE_MENU` (back to GAMEDAY), `CHOOSE_TEAM` (out of the
create-character grid), `ROSTER_DECISION_PROMPT` (out of the prompt) and `EA_MUSIC` (back to the
title). No hub is marked (`HUB_GAMEDAY`/`HUB_WEEKLY`/`HUB_BYE`'s Back opens `QUIT_CONFIRM`,
`DRAFT_HUB`'s opens it too), `FRANCHISE_LANDING` is not (its Back opens `EXIT MADDEN`), no
`GAME_STATE_SCREENS` entry is, and no dialog that Back would *cancel into a save prompt* is
(`SAVEPOINT_DIALOG`, `PLAYER_EDIT`, `PLAYER_EDIT_APPEARANCE`).

**`nearest_screens` is a diagnosis only.** `screens.nearest_screens(frame, catalog)` ranks how much
of each screen's evidence a frame carries. A frozen stop puts the top three in its `info`
(`stop.json`'s `nearest`: `screen`, `score`, `matched`, `missing`) so a person can see what the frame
almost was. **Nothing may press a key on that ranking** (plan D3): a screen that merely scores
highest has not been recognised, and the corpus miner reads the same list offline.

**What stays a plain UNKNOWN, and why (38 of 877 unrecognised looks on 2026-11-17).** A recognisable
screen whose labels OCR'd past its anchor is *not* given a signature, because a signature would
hide a real anchor gap: a hub whose anchors all failed, a boot splash whose prompt has not drawn
yet, and fragments of the opening-graphics cards (`PANTHERS`, `SONY`, a player stat strip). The rest are one-off captures of JR's own desktop.
Adding a signature for any of them needs a frame, a name and a reason, the same as the table above.

**Proving a signature or an entry.** Replay every saved look through `classify` and
`unknown_signature` (`data/pilot_runs/**/steps/*.json`, ~9,000 looks) and diff the class against
the parent's catalog: a new entry must change **only** its own frames (this batch: 6 title frames,
0 others), and a signature must never match two entries for one frame. `tests/test_madden_pilot_catalog_coverage.py`
pins each verdict on its own saved frame, and replays the twelve runs when the (git-ignored) run
directories are present.

## 4. Routes

Arrows are the catalog's exits. `goto(target)` takes the shortest route and plans again after every hop, so an interrupt (Coach Progress) or a recap is handled on the way.

- **Load a tuning franchise:** FRANCHISE_LIST → the `TUNE-<x>` tile → Space → PROGRESSION_WARNING → Proceed → (a clone older than build 3487906 raises `FRANCHISE PATCHING SUCCESS` here, one Space) → (loading, about 25 s) → HUB_WEEKLY. **`jobs._load_franchise` accepts the patching modal at either wait** (after the warning, or on its own when the warning does not come) and dismisses it, so an older clone loads unattended; the post-patch baseline (D40) does not raise it. **The tile name is read by OCR, so it has to be readable:** the walk finds a tile by its own text, and a save whose tile OCR mangles cannot be walked to and stops the load with `couldn't find the <tile> tile in CURRENT FRANCHISES`. `CAREER-TUNE-P4A`'s tile reads `TUNE-UA` (2026-11-12, check-d's P4-01) and `CAREER-TUNE-NF1`'s reads `TUNE-NFI` — a trailing `1` reads as capital `I` (2026-11-13, P4-05; `TUNE-NF2` read cleanly), while `CAREER-TUNE-BASE26` reads `TUNE-BASE26` cleanly. **A name read one glyph short is resolved when exactly one save fits** (2026-11-29, `builder-107`, M-3085): `CAREER-TUNE-DSBV` read `TUNE-DSW` on every frame of a whole season (the `B` never read, the `V` read as `W`), and a dropped letter cannot be folded back, so `jobs._tile_resolved` accepts a reading one OCR slip from **one** save whose own name does not also read on the frame — the neighbouring `TUNE-DSB` was on screen and reads correctly, so it cannot be the bordered tile — records it as `tile_aliases` on `result.json`, and `Pilot.tile_alias`/`ocr_label` make `confirm_on`'s own read-back accept the same reading. Two candidates, or a reading that is a save's own name, refuse as before. **The slip has to be a misread, not a cut** (2026-11-30, `builder-109`, M-3107): a reading that ends in `-`, is shorter than `TUNE-` plus three characters, or is a strict prefix of a save's name is a tile name OCR truncated — a stale tile the folder no longer holds, an autosave read `TUNE-DSBT-` — and it never resolves to that save; nor does a glyph missing at the **end** of the read, because that is exactly what a cut name looks like. Only a glyph dropped **inside** the name resolves (`jobs._ocr_slip_shape`): a substitution or an added glyph that survives the folds makes a save a *candidate* — so a reading that fits two still refuses — but never an answer (2026-11-30, `builder-110`, M-3133), because the measured look-alikes are already free through the folds. **Every one-slip fit is a candidate** (2026-11-30, `builder-111`, M-3160 N-5): the candidate test is the folded one-slip distance itself, so a live save that matches only through the `W`→`V` fold or as an end-cut counts too — with `{TUNE-DSV, TUNE-DSBV}` in the folder and the border on the live `TUNE-DSV` read `TUNE-DSW`, the read fits two saves and refuses instead of resolving its neighbour. Two inherent limits remain, and only the main-menu rebuild guards them: a stale tile one inner drop from a save (`TUNE-DBV` with `TUNE-DSBV` in the folder) and a stale tile genuinely named `TUNE-DSW`, which is byte-identical to M-3085's misread. The walk's own `find_tile` knows the same proof, so it steps onto a short-read tile from wherever the border starts (the clone's newer autosave first, the tile one to the right) and not only when the border already sits on it, and the alias is used on CURRENT FRANCHISES alone and re-proved on every walk. The stepped engine's `FRANCHISE_LIST` load (`step_advance.py`) still steps with `highlight`, not the walk, so a one-glyph-short tile still refuses there. So a clone a load has to walk to is still best named in **letters only**, and a new clone's tile is checked on the list before a long run; a misread that loses two characters (`TUNE-P4A` → `TUNE-UA`) is still not resolvable. The list is ordered by **the save's own date** (not the file's mtime — a copy changes only that) and autosaves are tiles of their own. The pilot reads which tile carries the white border, picks the direction from the two labels' x positions when both are on screen, and presses one arrow at a time, looking after each, until the border is on the target; a press that does not move the border is the list's edge, and it then goes the other way. Jumping by the saves folder's order is wrong (2026-11-10). **Every load enters CURRENT FRANCHISES from the main menu.** The pilot backs out to the main menu (at most three Back presses, stopping at `MAIN_MENU`/`MAIN_MENU_RAIL`, or at `FRANCHISE_LANDING` on a one-mode pack) and enters Franchise → CREATE / LOAD again before walking: Madden builds the list when the screen opens, and a list that was already up keeps tiles for saves no longer on disk and misses a clone made while it was up (JR, 2026-11-10; a p2g run walked a stale list and never saw its clone). One more Back on the main menu opens `EXIT_MADDEN`, which is dismissed, never confirmed. **On a one-mode menu pack (Mu Franchise Only) this needs no change:** that pack draws its Franchise panel where the vanilla landing page is, and the rail strip it shares (`LAST PLAYED`, `AUTHENTIC`, …) is what `_leave_to_main_menu` recognises, so the same back-out-and-re-enter lands on the panel and CREATE / LOAD (live 2026-11-11 on Mu Test). Back on it opens `EXIT_MADDEN` too. The walk itself moves **three presses at a time** and looks for the tile anywhere in the frame (a page shows more than three), then steps onto it one tile at a time — one press per look needed minutes for 170 saves. The bordered tile is read against the frame's own names as well as the saves folder's, so a stale list is still readable. **It then checks the load:** the hub's own header must name the same year (and week, in a regular season) as the save file it meant to open, else it stops rather than sim the wrong season (2026-11-10: a lost arrow press loaded the previous save, 2028 week 1, under the name of a 2026 clone). **The header check tolerates exactly one measured OCR slip, in one direction and only behind that tile proof:** a hub digit read `1` where the save holds `7` (the hub drew `2027: WEEK 11` and OCR read `2021: WEEK 11` twice in twelve advances, and week 7 read `2026 WEEK 1`, 2026-12-01) agrees; `7` read for `1`, any other pair, and a header with no tile proof behind it still refuse (M-3276 MED-1). **A two-digit week is read correctly or refused** (M-4299/M-4307, `builder-187`; corrected by `builder-189`, M-4316): the cpu backend draws `2027: WEEK 1]` for `WEEK 11`, and a truncated token is never believed as week 1 (`jobs._WEEK_TRUNCATED`, which also refuses the corpus's `1'` `1"` `1*` `1>` `1[` `1 ]` and `1 |` shapes). A cut WEEK token whose band read fails returns a **WEEK header with no week** — not `None`, which `_verify_loaded` accepted against any save — and `_verify_loaded` stops on it as unproven; a `WEEK*` token also never becomes a phase named `WEEKI`/`WEEKl`. **Every week header whose digit OCR dropped or replaced is now unproven, never absent** (audit-c1 M-4342 N2, `builder-191`, 2026-12-10): a `<year> WEEK<S>` header line that yields no week goes to the band, and when the band also cannot prove it — a bare `2026: WEEK` with nothing after it (216 real frames), `WEEK/` (26), `WEEK]` (21), `WEEKU` (8), `WEEKS` (3) — `read_header` returns `{"phase": "WEEK", "week": None}` so `_verify_loaded` stops, never `None`, which loaded a wrong-week save on all ~274; **a colon header is band-read too** (JR's decision, 2026-12-10, M-4373): `header_band._anchor_words` anchors `2027: WEEK` and the glued `2028:WEEKU` / `2027:WEEK` token as the header, so the band reads the colon header's own digit cell instead of leaving every colon frame unproven; the preseason hub draws the same header, so the words still never decide the phase (the save must say PRESEASON) and an unsure cell is still no read — on the right-save sweep the colon frames' own band reads are 233 correct / 9 None / 0 wrong, and their stops are 484 -> 94 (242 proved 9, 242 unproved 85) — not the 484 -> 18 first reported, and 128 hub frames read a band week, not 118 (`3e869844`'s counts); this batch's year read takes the 91 corpus frames whose OCR year disagreed with the drawn one, so the right-save sweep falls from 366 to 275 unproved stops with no new stop, 132 proved unchanged. A glued token whose digit OCR **dropped** keeps it inside the OCR word, so it cannot be cropped and stays `week: None`; a person looks. **A glued token that still carries its digit is read from the token's own cells** (M-4427, 2026-12-10, the P6-04 replay's 2027 WEEK 5 loads): both backends read the drawn `2027: WEEK 5` as ONE word `2027:WEEK6` - glued, and with the digit misread 5 -> 6 - so `_anchor_words` found no separate `WEEK` word and every read of the digit cell came back empty, and `_verify_loaded` stopped the replay on four looks in a row. `header_band.glued_token` recognises that shape (inside the band's own box, nothing after it on its line, no overlay) and `glued_cells` measures the year at the token's left edge (2.2 token heights) and the week cell at its right (the last 0.5 heights); `read_glued_header` reads both from that frame's pixels at two upscales that must agree, so the drawn 5 wins over OCR's 6. Since M-4431 the cell starts at the first blank column after the drawn `K`, so a glued **two-digit** week is read whole at two upscales that agree (`2027:WEEK17` → 17, `2028:WEEKU` → 14), and the CPU backend's 31 px token box for the same screen measures the same drawn glyphs (`hub_week_glued_cpu_0005` proves its drawn 5). A box that ends inside the digits proves nothing rather than reading a cut week (M-4474 N2). A second carried shape is read the same way (the same looks, 2027 WEEK 11): `2027:` as its own word and `WEEKII` for a drawn `2027: WEEK 11`, where `_WEEK_RE` would translate OCR's `II` into 11 - and a drawn 13 reads `WEEKII` too - so `carried_week_word` measures the `WEEK` letters (2.3 token heights, 36 px at 16 px on this screen) and `read_carried_header` reads the week cell right of them and the year left of them from the pixels at two upscales that must agree (11 and 2027 both read; 2.0-2.1 and 2.5 heights read nothing). The shape is narrow on purpose - a glued `2027:WEEK` with the digit dropped, and the ordinary `2027:` + `WEEK` two-word header, keep their own paths - and fixtures `tests/fixtures/pilot_lv/hub_week_glued_0005.*` (winrt) and `hub_week_glued_cpu_0005.*` (cpu, the unproven half) and `hub_week_carried_0011.*` (the `WEEKII` shape) pin all three. **The ordinary OCR line's year is proved from the pixels too** (JR's decision, 2026-12-10, audit-c1 M-4403 R1-b, `builder-195`): a header whose `<year> WEEK n` line OCR read completely took the OCR year, and OCR misreads it — 103 corpus frames draw 2026 and read `2028:`, and **55 of them accepted a 2028 save at the drawn week** on both tile states (50 more draw 2027 and read `2021:`, which stops the right save); `header_band.drawn_year` reads the header line's own year cell and the drawn year wins wherever it reads; the 153 frames it corrects are checked by eye (103 × 2028→2026, 50 × 2021→2027 — not the 244 first reported). **The week from the same misread line is not trusted either** (audit-c1 M-4413 F1): when the drawn year differs from the OCR year the OCR week is kept only if `header_band.reread_week_digits` reads the same week; a band that reads nothing or another week leaves the header unproven (`week: None`) and the run stops — 54 corpus frames misread both (W9 as 2028/W8, W15 as W16, W16 as W18, 2027 W3 as 2021/W8), and the year fix alone let each accept a wrong-week save from the same season on both tile states (108 wrong accepts), while the band reads the drawn week on all 153. **A week whose pixel year cannot be read is unproven too** (JR's R1-b ruling, audit-c1 M-4413 F3): on a real frame (its PNG exists) a `drawn_year` of None makes the ordinary read `week: None`, so 469 real frames (314 GAMEDAY cards, 155 faded header bands) stop instead of loading on the OCR year; a frame with no PNG (a dry-run fake or an offline replay) keeps the OCR year, the audit's own no-PNG class. **A header OCR read without its year word is a WEEK header, never None** (audit-c1 M-4342 Y1, `builder-193`, 2026-12-10): a lone `WEEK…` header-band word — `WEEK a`, `WEEK3`/`WEEK9`, `WEEK 99`, `WEEKS`, `WEEK99`, `WEEKII`, `WEEK 9`, `WEEK l]`, `WEEK I`, `WEEKI`, 247 real regular-season frames — used to return `None`, which `_verify_loaded` read as "no header" and accepted at **any** week (36 of 36 wrong saves, and a live run finished `ok` with `franchise_missing: [tile, hub_header]`); it now reads `{"year": Y, "phase": "WEEK", "week": N or None}` — the week from the band's pixels where a separate digit token bounds the cell, never the OCR digit (`075712/0125` draws 7 while OCR reads 1, and reads 7), and **the year from the 4-digit cell left of `WEEK`** (JR's decision, 2026-12-10, audit-c1 M-4391 R1: a yearless read proved no season, and `032218_portrait_spike_coker/0004`, drawn 2026 WEEK 4, accepted a **2028** WEEK 4 save on both tile states) — so a wrong save stops; a year cell the pixels cannot prove leaves the whole header unproven, so the same week of another season never loads. `WEEKLY` is the hub title and a bare `WEEK` is BYE WEEK / DIVISIONAL WEEK, so neither is read. A `sim_season` started from a PRESEASON or OFFSEASON save whose every hub look drops the digit now uses the save's own header instead of stopping "refusing to sim an unknown week" (audit-c1 M-4342 L1), and **the save decides the start even when the hub does read a week** (audit-c1 M-4391 F1): Madden draws the preseason hub exactly like a regular-season week (`2028: WEEK 3`), so a run from a `PRESEASON_3` save used to "arrive" at once — `status: ok`, `weeks_simmed: 0` — on L1's own three real colon preseason frames; the save's header is the stop after every advance until it reaches the regular season, `regular-season-end` counts from week 1 (PRESEASON is before a regular season, not past week 18) and **only the run's regular-season advances count toward the proof** (audit-c1 M-4403 F2: a stage before week 1 used to count as a week, so a PRESEASON_1 start with the d48 jump reported `ok` at save W16 and an OFFSEASON_0 start a 20-week season at W10), the switch from preseason to regular season re-reads the save over the settle, takes only a save file this run's own advance wrote (`before`'s start mtimes) and requires a readable hub week that agrees (M-4403 F3/M-4413 F2: the real stages are PRESEASON_0..3, drawn `WEEK k+1`, so the stage-3 hub draws `WEEK 4`; a stale run-ahead `-AUTOSAVE` at WEEK 1/2 with a lagging write, or a weekless hub, used to take the switch early), **an OFFSEASON start is refused with nothing loaded or pressed** (JR's ruling, 2026-12-10, M-4403 F4; TUNING_LEAGUE §6 — `advance` drives one stage at a time), and the safety cap is back to 30 presses, and the advance receipt no longer names a `WEEK None` read as its stop (L3): the save's own header stands in. Every caller treats a weekless WEEK read as **unread** (audit-c1 M-4342 N1: `2a9f427e` is a regression): `_week_now` retries it like `None`, `_done` never compares it (`head["week"] >= n` raised `TypeError` through `sim_season`, recorded as a crashed job with no stop), and `sim_season` falls back to the save's own header or stops with "refusing to sim an unknown week" instead of raising. The band crop starts just right of the `WEEK` word, never at the OCR digit word's own left edge (that box begins inside the first glyph, and anchoring on it read 1 for a drawn 3 or 9 on six P6WINDOW frames), uses the digit box only to bound the right edge, cuts the crop to the ink row the `WEEK` word sits in, ranks templates by plain distance with **no** hole-count override (it turned the corpus's 15 into 16 on 28 real frames, while its one claimed repair was a frame that draws 15), and reads the cell twice (3x and 4x) so the two must agree; 11, 12, 13, 15, 16 and 18 all read themselves, an unsure glyph is `None`, and on the 3,984-frame header corpus the reread is 3,972 correct / 133 None / **0 confident-wrong** (`2a9f427e`; parent 3,906 / 161 / 38), and a wrong-save sweep finds **0 accepts from `head=None` on a drawn WEEK header** (proved or unproved tile) where `2a9f427e` accepted every such frame. The pixel reread is **not** a second signal for a two-digit week — that is the measured error (`11 -> 7`, `15 -> 16` before the override was removed) — so `_verify_loaded` refuses the disagreement and stops for a person instead of loading. A year-only slip beside a week that already agrees is settled on the year reread instead (a two-digit week no longer stops on it), and the one-digit quirky rescues stay. And the winrt backend's only tile failure, `TUNE-P6WlNDOW` for `TUNE-P6WINDOW` (a capital `I` read as lower-case `l`), matches through the fold now that `L` folds to `1` beside `I`. **Every header cell is now measured from the drawn glyphs, never from a fraction of the OCR box** (audit-c1 M-4431 F1, M-4436 F1-b/F2-b, `builder-197`, 2026-12-11): `header_band._token_cells` finds the header line as the ink block holding the token box's own middle row, reads its column runs, anchors the drawn `W E E K` (the two E's are one glyph, W and K are wider) and starts the week cell at the first blank column after the K. A glued two-digit week is therefore read whole at two upscales that agree (`2027:WEEK17` → 17, `2028:WEEKU` → 14; the old fixed 0.5 h trim read 7 and 4 and accepted a save at those weeks on both tile states), while anything that does not parse stays unproven. The carried `WEEK<digits>` letters cell ends at the drawn K too (a 2.3 × 28 px box ran onto the `(3-6-0)` line below and read 5 for a drawn 11), and a real frame's year the pixels cannot prove leaves the carried header unproven instead of falling back to the OCR year (JR's R1-b ruling). The same measurement reads the CPU backend's 31 px token box correctly, so `hub_week_glued_cpu_0005` now proves its drawn week 5 instead of stopping. **The band reread is a refusal on every ordinary OCR-week path** (audit-c1 M-4441 F3): a drawn year that agrees with OCR's no longer makes the week trusted unchecked — where the band reads a different week the header is unproven and the run stops (the live `2028: WEEK 16` read as WEEK 18 was accepted on both tile states while the right save stopped); a band that reads nothing still refuses nothing. **A phase is never taken from a stage tile** (orchestrator-19 M-4450): a postseason hub draws its remaining stages side by side (`NFCCHAMP | PRO BOWL | SUPERBOWL | STAFF WEEK | RE-SIGN WEEK`), and when two or more phase labels are on a frame none of them is the hub's own header (`jobs._phase_label_names`), so `read_header` is None and the stop comes from the save — the RPLY walk logged PRO BOWL → RE-SIGN on the Super Bowl week and ended the season one stop early. **An advance that reads a backwards week hands back** (M-4441 F4): `from {2028,WEEK,18}` to `{2028,WEEK,17}` used to be `ok`; `jobs._week_goes_backwards` stops it so the walk never records an advance that did not happen (an unchanged read stays the existing "left the stop where it was" stop). **A season walk checks the save's own year** (M-4446 run-driver MED, wired by M-4474 item 4): `advance --year Y` refuses a save whose header names another year before it loads or presses anything, `season_loop._run_body` reads the clone's own header (`jobs._save_header`) and names that year on the walk, the RPLY/P6WINDOW/WNDW `run_seasons.py` drivers call `jobs.require_season_year(header, year)` on entry and pass `year=int(year)` to `walk_season`, and `jobs.require_season_year` is the same guard for any driver's own entry.

**A header cell is measured from the drawn glyphs and a phase only from the hub header's own position** (M-4474 N1/N2/N3, `builder-199`, 2026-12-11). N1: a carried `WEEK<digits>` token whose drawn letters cannot be measured on a real frame is an unproven WEEK header — the old fallback placed the letters cell at the OCR box's right edge, inside the drawn `11` of a narrower box (39.2 × 16.8 on P6WINDOW `week_10/0031`), read the trailing `1` at both upscales, and accepted a **2027/W1 save on both tile states**. N2: `_token_cells`' right edge is the first blank run one glyph high past the box, so a token box that ends inside the week (`2027:WEEK17` at ×0.6 width) reads the whole drawn 17 and a box that cannot reach the digits proves nothing, never the cut 11. N3: the phase comes only from the hub header's measured position (`x/W ≤ 0.18`, `0.10 ≤ y/H ≤ 0.26`) and a hub-position line is not a competing label, so the stage strip (`NFCCHAMP | PRO BOWL | SUPERBOWL | STAFF WEEK | RE-SIGN WEEK`, `x/W ≥ 0.29`) never names the phase: 90 HUB_GAMEDAY and 133 ADVANCE_MENU frames that read PRO BOWL now read None, the RPLY staff-week and PROTORUNC FA-prep frames read None, and the hub-position STAFF (P6REH `week_20/0032`) and SUPER BOWL headers still read. **A one-digit band read is a candidate for the proved tile's one-digit settle** (JR, 2026-12-11, M-4474 item 5): a WEEK header whose OCR digit and band reread disagree is still unproven, but `_verify_loaded` on a proved tile accepts when the drawn year and the band's one-digit week both equal the save's own; a two-digit week never settles (M-4299), so the 23 frames that OCR read 1 for a drawn 7 are settled again and the right-save sweep's proved-tile stops fall from 285 to 241 over the 4,105-frame population, unproved unchanged at 285. Measured: the band reread stays 3,972 correct / 133 None / 0 confident-wrong on the 4,105-frame header corpus, the 2025–2029 × W1–18 sweep finds 0 wrong-reading headers, and ±40% box perturbations give 1,608 right / 1,136 None / 10 wrong (all the pre-existing ×0.8-width year misread, the same on the parent). **The settle requires OCR's own week text to be one glyph and reads its band cell from the drawn K** (audit-cp M-4514 F1, `builder-201`, 2026-12-11): the cell the settle trusted started at the OCR WEEK box's right edge, so a box drawn 1.2–1.4× wide started inside the first digit — a spaced two-digit week read only its trailing digit (drawn 11/15/18/10 read 1/5/3/1) and a drawn 8 read 1 — and four real frames (p4tune `0110`, p5loop3 `week_14/0036`, `2026-12-04_152748_quit/0002`, P6WINDOW `week_10/0021`) accepted a wrong one-digit save on the proved tile, as did 51 of 12,666 perturbations. `_ocr_week_is_one_glyph` refuses any two-glyph token (all 44 legitimate settles read `1` or `8`), and `reread_week_digits_measured` starts the cell at the first blank after the drawn `K`, so a drawn 8 with a widened box settles its own week and never a W1 save; fixtures `hub_week_spaced_2digit_{0010,0011,0015,0018}` and `hub_week_spaced_1digit_0008`, the right-save proved stops stay at 241/285, and the perturbation sweep has 0 wrong accepts through the settle. **A week the drawn glyphs cannot measure is no settle at all** (audit-cp M-4538 N1, `builder-204`, 2026-12-11): the settle kept `trusted_week = measured if measured is not None else rw`, so a measured read of `None` fell back to the ordinary box-anchored reread — exactly the read that can start inside a glyph. P6REH `week_05/0031` and P6REH3 `week_08/0019` (drawn 2026 WEEK 9, OCR token `9`) with the WEEK box ×1.2 give an unproven header, an ordinary reread of 1 and a measured read of None, and the fallback accepted a **2026/W1 save on the proved tile** (12 W9 frames have this shape). The fallback is deleted: `measured is None` means no settle, so the W1 save stops on both tiles and the frame's own W9 save stops for a person. Fixtures `hub_week_p6reh_w9_0031` and `hub_week_p6reh3_w9_0019` (the real 2882×1623 frames, top 1100 rows), the right-save sweep stays at 241 proved / 285 unproved with all 44 settles measured, the measured-read corpus stays 3,978 right / 127 None / 0 wrong from ×0.8 to ×1.4, and the perturbation sweep has 0 wrong accepts through the settle.

**T-23 year/week second signal restored (2026-12-17, `t23-year-mismatch-safety`, M-5405; claim narrowed by `fix-t23-year`, M-5471).** The live header read proves the year from the drawn header band. On the **ordinary OCR `<year> WEEK n` line** the band's own week digits (`reread_week_digits`) check OCR's week: where the drawn year differs from OCR's the OCR week is kept only when the band reads the same week, and where the drawn year agrees a band read of a different week leaves the header unproven (`week: None`) — a band that reads nothing refuses nothing. On the **glued (`2027:WEEK…`), carried (`WEEKII`) and short/mangled `WEK` header paths** the week is recovered **directly from the drawn glyphs** at two agreeing upscales, never compared with the OCR digit: a drawn `12` whose OCR reads `WEK 18` reads `{2026, WEEK, 12}`, accepts 2026/W12 and refuses 2026/W18 on both tile states. The proved-tile two-digit settlement prohibition is separate from that direct read: `_verify_loaded` never lets a pixel reread *settle* a two-digit disagreement (M-4299). So the old `pshd_0024` looseness is closed without reintroducing the 103-frame false-stop class: `pshd_0024` (pixels 2026 WEEK 9, OCR `2028: WEEK 8`) reads `{2026, WEEK, None}` and stops a 2026 WEEK 8 save on both tile states; a 103-frame-class look (pixels `2026: WEEK 1`, OCR `2028: WEEK 1`) reads `{2026, WEEK, 1}`, accepts 2026 WEEK 1 and stops 2028 WEEK 1; a drawn two-digit week (`2026: WEEK 13` read `2028: WEEK 13`) reads `{2026, WEEK, 13}` because the band agrees with OCR's week, accepts that 2026 WEEK 13 save and refuses 2028 WEEK 13 / 2026 WEEK 18, while a two-digit band disagreement is still never settled by the pixel reread. A real frame whose pixel year cannot be read is unproven (`week: None`) on the ordinary, glued, carried **and colon/`WEK` band** paths — `header_band.read_band_header` no longer keeps the OCR year beside a proved band week when the year cell does not read (a synthetic `2028: WEEK` line over the real 2026 WEEK 4 frame with its year cell blanked used to accept a 2028/4 save on both tiles); the OCR-year fallback remains only for a frame with no readable picture (a dry-run fake or offline replay). Synthetic regression tests for the 103-frame class, drawn two-digit week corroboration (12 proved and 12 unproved tile calls, every refusal a safety `Stuck`), true wrong-week/wrong-year mismatches, the WEK fixture direct read, the explicit `head` reread receipt, T-22's save-first evidence-only hub read and the colon-band blanked-year refusal are in `tests/test_madden_pilot_lv_fixes.py`; `sim-season`/`boot-game` keep `_verify_loaded`, and all hard guards (save policy/sha/watcher, `--year`, never press blind, quit guard) are unchanged.
- **Managed (canonical) run:** `sim-season --managed --save CAREER-MU2026 --to "week N"` takes the same route with the `MU2026` tile: CURRENT FRANCHISES allows that one tile for this run (the catalog otherwise permits `TUNE-*` only), the hub header must still name the save's own year and week, and the closing quit writes `<save>-AUTOSAVE` and returns to the franchise list. `CAREER-MUBASE` never takes this route. In place (`--franchise`) the tile must be the save's own, and the quit guard is lifted only for that tile (P7-00e F1, audit M-0814).
- **Boot straight into the user's game (P8-12, V2 §8 route 2):** `boot-game --save CAREER-TUNE-<x>` → the cold boot (ACCOUNT ERROR → splash → title) → CREATE / LOAD → the save's own tile → Proceed → the hub (a regular-season game week that matches the save) → GAMEDAY → PLAY SEASON GAME → the pregame card → READY. The card is one screen with two catalogued readings — `GAME_PREGAME_PIVOT` when OCR reads its `BACK` footer and `GAME_PREGAME_PRIMETIME` when it does not — and `jobs._open_game` presses the same unlabelled SELECT on either, so the chain does not stop on a card that OCR read poorly (M-1801). `--to kickoff` also presses READY and stops on the kickoff (kicking or receiving view). Neither variant kicks off or calls a play. A timeout or an unrecognised screen writes `handback.json` and leaves the game for JR.
- **Sim one week:** HUB_WEEKLY → Z → HUB_GAMEDAY → highlight ADVANCE WEEK (border checked) → Space → ADVANCE_MENU → NEXT WEEK → Space → (sim, under 20 s) → COACH_PROGRESS ×3 (Space each) → HUB_WEEKLY (read `2026. WEEK N`).
- **Savepoint:** HUB_WEEKLY → Tab → (back to the hub).
- **Quit a franchise:** hub → Backspace → QUIT_CONFIRM → Up → Space on YES → FRANCHISE_LIST. This writes `<save>-AUTOSAVE`, so it is `TUNE-*` only unless JR allows it.
- **Out of a recap:** WEEKLY_RECAP → Backspace (repeated) → HUB_GAMEDAY.
- **Out of a roster prompt:** ROSTER_DECISION_PROMPT → Backspace → HUB_WEEKLY.
- **The guarded Tier T acceptance route (2026-11-17, builder-39):** hub → **Z** one page left at a time through the tab ring (GAMEDAY → OPTIONS → LEAGUE → COACH CENTRAL → MANAGE ROSTER → WEEKLY HUB, measured with one press and one look per hop; **C is not the general tab walk** — it is one tab on a clean ring and double-registers after a live switch, so it is catalogued for exactly one edge, `HUB_WEEKLY` → `HUB_ROSTER`, 2026-11-18) → `HUB_OPTIONS` → highlight `USER TEAMS` (border checked) → Space → `USER_TEAMS` (read the list; Space on a named row opens its ACTIONS, where **only `SWITCH TO THIS CHARACTER`** is allowed and autopilot, league owner, cap penalties, commissioner and morale are refused) → Back → `HUB_OPTIONS` → Z → LEAGUE → Z → COACH CENTRAL → Z → `HUB_ROSTER` → `['walk', 'INJURY REPORT']` and Space → `INJURY_LIST` → confirm the player's own row → `PLAYER_CARD` → `rail` walk to `EDIT PLAYER` (seven Downs, each verified against the rail's outline, `2026-11-18` builder-64) → Space → `PLAYER_EDIT` → five C presses → `PLAYER_EDIT_APPEARANCE` (the lit 3D head — capture here, press nothing) → Back → `PLAYER_EDIT_EXIT` → **`discard_changes()`**: move to `DISCARD CHANGES`, read the border back, then Space → `PLAYER_CARD`. The live proof is `data/pilot_runs/2026-11-17_playeredit_*` (frames `…_teams/0005`, `0011`; `…_try/0005`; `…_edit/0010`, `0015`; `…_out/0002` SAVE highlighted, `0003` DISCARD highlighted). **Never** quit the franchise to leave: close Madden with the driver's graceful kill so nothing is written. **A `USER_TEAMS` overshoot** (one Down past the last row) opens the create-character grid `CHOOSE_TEAM`; one Backspace leaves it for the Weekly Hub (measured 2026-11-17, frames `0075` → `0076`), and nothing on that grid can be confirmed.
- **The roster list — a healthy player (2026-11-17, builder-44; the hub edge corrected 2026-11-18, builder-61):** hub → **one `C` from `HUB_WEEKLY`** (measured on a fresh load, `data/pilot_runs/2026-11-17_2235_tier_t_verdict/steps/0148_HUB_WEEKLY` → `0149_HUB_ROSTER`) → `HUB_ROSTER` → highlight+confirm **`ROSTER`** → `ROSTER_LIST` → confirm the player's own row (`SELECT VIEW PLAYER CARD`, border checked) → `PLAYER_CARD` → on as the Tier T route above. `Pilot.plan("HUB_WEEKLY", "ROSTER_LIST")` is the graph: one `tab_next` hop, then `highlight ROSTER` and `confirm ROSTER`. The four-Z ring walk builder-44 pinned is **not** a walk `goto` can finish — two of its hops are pages the catalog names `HUB_OTHER` (COACH CENTRAL, then LEAGUE), so a hop that changed nothing but the page's name waits out its settle budget — which is why the page was reachable only intermittently; Z still walks the ring the other way (`HUB_ROSTER` → `HUB_WEEKLY` → …) and `HUB_OTHER` keeps its Z edge onto MANAGE ROSTER. **The C edge is gated by `Pilot.tab_refusal`:** it is the exact press M-1892 FINDING B measured double-registering after a live `SWITCH TO THIS CHARACTER`, so a pilot that made that switch refuses to plan the page and sends no key. **The page opens with the border on `ADJUST LINEUP`**, so the exit carries the `highlight` step: confirming `ROSTER` straight off the arrival frame sent no key and stopped (audit A2 F1). **`ROSTER` is confirmed from its selection rectangle, not its label:** while it is selected its own word is not on the frame, so `Pilot.confirm_on` falls back to the one row-height bright band between `ADJUST LINEUP` and `CONTRACTS` (`row_anchors`) — and only when the label's box is absent, the band is 184–241 px (58 px) in that 126-px gap, and `ROSTER` is in `confirm_ok`. `Pilot.highlight` makes the same read: a row proved selected by that geometry counts as highlighted, so the walk does not stop on the row it has just reached. A neighbour's selection (18–19 px sliver in the same gap) or a missing PNG is a **stop with no Space**, and `CONTRACTS`, `DEPTH CHART` and the rest stay refused. **`ROSTER_LIST` is measured now** (2026-11-18, builder-64): `tier-t-verdict`'s own live look (`steps/0155`, the Panthers' page) shows the anchors this entry was built on — `VIEW PLAYER CARD` / `PLAYER NAME` / `SORT`, the card preview — and none of the injury columns, so `todo` is gone and the frame is pinned as `tests/fixtures/pilot_playeredit/roster_list_0155`. **The MANAGE ROSTER page is a hub** (`jobs.HUBS`, `step_advance.HUB_SCREENS`, `vision_bench.KIND_BY_SCREEN`): it was split out of `HUB_OTHER` and left out of those three tables, so a load that landed on it waited out `_load_franchise`'s budget and `advance` refused it as "not a hub" (audit A1 HIGH-2).
- **A live-switched session cannot reach MANAGE ROSTER (measured 2026-11-17, M-1892 FINDING B):** after `SWITCH TO THIS CHARACTER` one tab press toward MANAGE ROSTER registers twice and the page is passed in under 150 ms; the ring then reads GAMEDAY → WEEKLY HUB → COACH CENTRAL → LEAGUE → OPTIONS, and switching back does **not** restore it for the rest of the loaded session. `Pilot.goto` therefore **refuses to plan** `HUB_ROSTER`/`ROSTER_LIST`/**`INJURY_LIST`** after a switch it made itself (`Pilot.tab_refusal`: a `Forbidden` stop with `safety: true`, written before the first look, so not one key is sent) — the injury report is behind the same dropped page and was missing from `MANAGE_ROSTER_SCREENS`, so the walk planned five hops *through* it and pressed `z` on the broken ring (audit A2 F2); `Pilot.plan` also skips a hop through any page the refusal names, so a child screen added under `HUB_ROSTER` later cannot be planned through it either. The supported input is a save whose **user team is already the target** — a live session persists the switch into a clone and the capture pass then walks the ring normally. The guarded `SWITCH TO THIS CHARACTER` and `DISCARD CHANGES` rules are unchanged; the pilot only records that the switch happened.
- **Skip a live event** (free agency, and the UDFA event after the draft): `_clear_pending_live_event` runs before
  every ADVANCE WEEK. It decides the event is on when the frame carries the tab's own `FREE AGENT FRENZ(Y)`
  headline or `ADVANCE HOUR` **and** the `N HRS` count beside it is not zero (`IO HRS` = 10 hours, `OHRS` = 0 —
  the tab outlives the event), or when the frame is `LIVE_EVENT_FRENZY_MODAL`, or when it already reads
  `ADVANCE WEEK LOCKED`. It then goes to the LIVE EVENT tab, `hold Escape` → LIVE_EVENT_FRENZY_MODAL → Down onto
  SIMULATE TO END OF FRENZY → Space → FREE_AGENCY_ENDED → Space on OK → the hub. **The clear returns True only
  with proof the event ended**: `FREE_AGENCY_ENDED` + OK, or a landing frame that neither reads `ADVANCE HOUR`
  nor `ADVANCE WEEK LOCKED`; otherwise it stops as `live event still running after SIMULATE`. Space is never
  pressed on ADVANCE_LOCKED (it has no button; its bottom bar reads SELECT), and **the banner itself is an
  immediate hand-back**: Escape was measured over the LIVE EVENT page only, so over GAMEDAY it does nothing
  (four holds and four tab presses per look, 240 and 316 frames, `p5loopd` stop_01-5/-6) and the pilot stops
  naming both the banner and the page instead of pressing. The live page has **no tab exit**: `goto` plans
  through the modal, because a one-hop `tab_next` to GAMEDAY beat the modal's two hops and pressed ADVANCE WEEK
  on a live week. **The page after the event is its own screen with its own two exits** (2026-12-01, M-3297
  NEW-HIGH-1): once SIMULATE has run, OK lands on the LIVE EVENT tab reading `OHRS`, which is
  `LIVE_EVENT_PAGE_ENDED` — C (`tab_next`) reaches GAMEDAY and Z (`tab_prev`) the OPTIONS page, both measured,
  while hold-Escape there opens nothing (309 and 292 frames). So the measured clear is: hold Escape → modal →
  Down → Space on SIMULATE → `FREE_AGENCY_ENDED` → Space on OK → C → GAMEDAY → ADVANCE WEEK. A clear that
  starts on `FREE_AGENCY_ENDED` reads the event as ended (the dialog carries the tab's own headline) and spends
  its one Space on OK.

- **Draft week:** DRAFT_HUB → Space on START THE NFL DRAFT → DRAFT_LAUNCH → Down → Space on SIMULATE DRAFT. The
  draft sim is long and lands on the recap stop; Mu plans its picks at DRAFT without writing them and overrides
  Madden's simulated draft at RECAP_UDFA via `redraft` (M-3557).
- **Catch-up on the real franchise:** load its tile (allowed for exactly this run) → hub → Z → GAMEDAY → ADVANCE
  WEEK → FORCE ADVANCE → sim → (the save's week must read exactly one later) → Backspace → QUIT_CONFIRM YES
  (`allow_quit`) → main menu → wait for `nfl_mirror_weeks` WRITTEN for the new week → repeat until a LIVE week
  or `--to-week`. The franchise stays closed while the league office replaces the save; the next load re-enters
  CURRENT FRANCHISES from the menu.

Not mapped yet: the way back from a mode landing page to the main menu (the pilot presses Back), settings screens, the post-season, and what Tab shows.

## 5. Jobs

`python3 -m tools.madden_pilot <job> [--run-dir DIR] [--dry-run]`. Each run gets `data/pilot_runs/<YYYY-MM-DD_HHMMSS>_<job>/` with:
- `steps/NNNN_<screen>.png` and `.json`: every look, with its OCR lines;
- `result.json`;
- `stop.json` on a stop;
- `handback.json` when a stepped run hands control back (§5.3), and `ready.json` immediately before a `watch-game` hold;
- **`machine`** — every one of those records carries this box's short, stable pilot name as a top-level field (`result.json`, `stop.json`, `handback.json`, and the preflight summary inside `result.json`), resolved once per run and never prompted for: `MU_PILOT_MACHINE` when it is set, else the host's own name (`pc1` on JR's box, any other host its own lower-cased name), so the second PC's artefacts can never be read as this one's;
- **`save_sha256`** — a job that names a `CAREER-TUNE-*` clone records the clone's sha256 on its receipt (`save_sha` holds the comparison and `save_sha256_after` what the run left), and refuses a clone that changed since the last run unless `--allow-changed-save` (§5.9);

and a stepped run (§5.3) also keeps `step_state.json` there, so the run directory — not the
process — is the session.

**Two boxes, two rules.** A second PC runs the pilot for a while (JR, 2026-11-17), so a run's
records name the box it happened on and no run may be ambiguous about it: **never the same save
on both boxes** (a save and its `-AUTOSAVE` are written by whichever Madden loaded it, and a load
on the second box would race the first's write), and **one database writer** (only one box's
`pipeline.watch_save` ingests a franchise database; the other box reads it, or writes a database
of its own). A board claim names the box too — `CLAIM · Madden PC (pc2)` — so nobody drives a
second box's Madden believing it is the first's.

A Muse session started with `tools/muse_session.sh` **may run these jobs**: the two-step benchmark in [`MUSE_EMBER_ROTATION_PLAN.md`](../done/MUSE_EMBER_ROTATION_PLAN.md) passed on 2026-11-12 (gate and numbers in [`MUSE_EMBER_EVALUATION.md`](MUSE_EMBER_EVALUATION.md) §2–§3), and JR's decision is Muse Spark 1.3 on OpenCode Go. The catalog above is still the driver — a Muse session acts at the stops, it does not replace the routes.

Every job that names a `CAREER-TUNE-*` clone reads its sha256 once before it launches or presses
anything and refuses a clone another writer changed (§5.9, `--allow-changed-save` is the escape);
Mu's own writers (the league office and `facescan_build save`) re-record the clone after their
verified write, and only when the clone they started from is the one the registry recorded, and a
spike passes the same guard.

Every job ends with one ntfy summary through `pipeline.notify`, on finish, refusal or stop. A stop also sends its own alert. Exit code 0 means ok or pass, 2 means unknown or handback (`boot-game`'s designed hand-back), 1 means refused or stopped.

| Job | Does | Refuses / stops |
|---|---|---|
| `launch [--pack "Mu Base"] [--timeout S] [--direct-exe PATH]` | Starts Madden with `cmd.exe /c start "" "<MMCModManager.exe>" -launch <pack>`, using `pipeline.game_launch`'s `command` and `manager_exe` helpers (its own `launch()` picks a per-game pack from the database, so it isn't used). **`MU_LAUNCH_TASK` is the opt-in elevated route, back on JR's word (2026-11-21, M-2430/M-2431).** It was retired on 2026-11-13 (audit-h5 F1) because `schtasks /run` cannot pass a pack, so the task started whatever pack its XML held while the receipt named the requested one. It now reads the named task's own XML (`schtasks /query /tn TASK /xml`) and **uses the task only when that XML launches exactly the requested pack** — a mismatch or an unreadable XML is a refusal naming both packs, never a fallback — and it records `launch_start: task:<name>` on the receipt beside the pack. This is how MMC's elevated symlink step runs **with no UAC prompt** (`\Mu Madden Research Launch` runs `MMCModManager.exe -launch "Mu Tune"` at `HighestAvailable`), which is what blocked every apply on 2026-11-21 between 23:30 and 06:40. Unset, the route is the direct `cmd.exe /c start` above, and the pack the job asks for is the pack the game loads and the pack the receipt fingerprints. **`applied_verified` is the applied tree's own record, not the config's name** (audit-c1 M-2584 and M-2588, after M-2582): the receipt carries `config_fingerprint` (what MMC was told to apply — the pack's ordered `entry_list` plus every enabled `.fbmod`'s size and mtime, in `files`) beside `applied`, which is `ModData/<pack>/Data/mods.json` as MMC wrote it — every enabled mod in the pack's order, each with a `version`, **no** mod the pack does not enable (a disabled mod left in the tree is applied content the pack does not name, audit-c1 F2), newer than the launch start (within a 2 s clock tolerance, F5), and with no MMC `crashlog*.txt` line written after it (F4: the quote is the crashlog's first line plus every line that is not an `at …`/`---` stack frame, so the message survives). A missing, partial, reordered, versionless or extra-mod receipt, or a crashlog line, reports `applied_verified: false` with the reason — so a refused or cancelled apply can no longer report `true`, as M-2582's `Mu Test` at 16:48 did while the season ran on base Madden. **An older tree is not stale by itself** (F1): when the pack name matches, MMC reuses the staged tree and leaves `mods.json` unwritten (`PC2_RUNBOOK.md:122`, `b20790bd`, M-1266), so a repeat launch of an unchanged pack keeps the old mtime. That case is verified only as an exact, ordered, versioned match **and** every enabled `.fbmod` written at or before `mods.json` (a file replaced under the same name is refused) **and** no crashlog line after the start; the receipt then records `fresh: false`, `basis: "mmc-reused"`. The `--direct-exe` route applies nothing itself, so it checks the tree (completeness **and** extras) without the freshness bound and records `applied.basis: "direct-exe"`; `jobs.config_fingerprint(receipt)` reads an older receipt's fingerprint from its `applied` key, but `mod_check`'s `--reuse-launch` refuses that older shape (it cannot prove the tree) and asks for a relaunch. `--timeout` is a whole number of seconds, at least 10 (`nan`/`inf`/`<= 0` are refused before the saves folder or the manager is touched), and it is **one budget** for the window wait and the menu wait together (audit-h5 F2). `--launch-grace S` (default 60, at least 10) is the shorter budget that follows the Mod Manager's own exit: the manager hands the launch to EA Desktop, so once it has been seen running and is then gone with no Madden window the job stops naming the EA client, with that client's own log tail in `launch_diagnosis`, instead of spending the rest of `--timeout` (§5.4, M-1783). **`--launch-stall S`** (default 240, at least 30) is the manager-alive counterpart (M-1838, §5.5): while `MMCModManager.exe` is alive the wait samples what it writes (`ModData/<pack>` file count and newest mtime, its own `run.bat`/`*.log`/`crashlog*`) and the titles of the **game's** windows; nothing advancing for that long stops as a hand-back naming the prompt it is waiting on — most often MMC's elevated symlink step — instead of sitting out the launch budget. **On the stop it also names a window another program holds**, read once from the driver's unfiltered window list for `MMCModManager.exe`/`EADesktop.exe`/`EAAntiCheat.GameServiceLauncher.exe` (`launch_stall.dependency_windows`, and "MMC Mod Manager has a window open: 'Update Profile SDK' … a person is needed at the PC" in the text, with the guessed cause replaced by what was observed and `applied: null` on the receipt) — a hint for JR, never something the pilot presses (`builder-104`, 2026-11-24, `MADDEN_FAILURES.md` §6 item 3). A manager that is still writing (a pack switch copies ~4.3 GB) keeps the whole `--launch-timeout`, and a machine where neither path can be read (`MU_MODDATA_DIR` names another install) never trips the cap. It runs the manager **from its own folder** (`launch_cwd`): started from anywhere else, Frosty's executor fails to load the pack ("errors occurred while attempting to load the following mod") and no Madden window ever appears — that working-directory bug cost three launch attempts on 2026-11-12 (MUSE_EMBER_EVALUATION.md §2.2). It also **refuses while another `MMCModManager.exe` is open**, because `start` on an open manager only focuses that window (and two managers race over `ModData`), so the pack would never be applied. It skips the start if Madden already runs. Because Madden reads the saves folder as it starts, it runs the same start-up recovery as the other saves-folder jobs (§5.1): an unrestored park is put back first, or the launch is refused naming `restore-saves`, before the manager runs. Then it waits for the `Madden NFL 27` window and presses through the catalogued cold boot — `ACCOUNT_ERROR` (Space on OK), `BOOT_SPLASH` and `TITLE_SCREEN` (Space on PRESS ANY BUTTON) — until a menu: MAIN_MENU, FRANCHISE_LANDING (a one-mode pack like Mu Franchise Only, whose whole main menu is the Franchise panel), FRANCHISE_LIST or a hub. `--load-stall S` (default 120, at least 60; §5.7) hands back early when that pre-menu frame stops changing, and `--no-preflight` skips the machine checks of §5.7 — by default they run first and refuse a doomed launch in seconds, with their answers on `result.json`'s `preflight`. **The EA splash is dismissed, not clicked** — except the offline `Continue with local data` button, which is an opt-in (`MU_PILOT_OFFLINE_CONTINUE=1` on a `MU_BOX=pc2` box) guarded click at EA's own root, see §5.4a (JR 2026-11-19, JR 2026-11-29): after every refusal has passed, a stale `EALaunchHelper.exe`/`EALauncher.exe` (past its own 60 s watchdog, or held behind EA's unanswered permissions dialog) is cleared together with `EADesktop.exe`, and the moment `Madden27.exe` exists the two helpers **and `EADesktop.exe`** are killed; `result.json` carries `splash` with `prelaunch` (including the helper's age and the dialog reading), `found`, `killed`, `stale`, `errors` and the timestamps. `--keep-splash` skips both kills and still records what was there. **A second launch after a dismissal works with no manual reopen**: the app is dead, the preflight's `ea-client` row reports that as expected, and the hand-off restarts `EADesktop.exe` itself (measured 2026-11-19 21:02:01, §5.4a; D38 — offline mode is supported). A `--dry-run` reads and kills nothing (`builder-87`, audit-10 F1). **`--direct-exe PATH`** (§5.4) is the opt-in direct route: MMC must already have applied the pack, and the job proves it before a key — the manager holds it, `ModData/<pack>` under the supplied exe's install holds files, and `datapath` (or `datapath.old`) beside that exe names the **same** pack — then starts `Madden27.exe` itself, with no `EALauncher`/RTP hand-off. The path may be Windows form (`C:\…`), WSL form (`/mnt/c/…`) or relative; it is stat-ed and started through one canonical local form, and the child runs from the game's own folder with the absolute Windows-form exe. The receipt records `launch_route: "direct-exe"` (`"mmc"` for this route), `direct_exe`, `direct_state`, `launch_caps` and — on a refusal before the start — the same route and caps. **The receipt also proves the launch's own data path** (`data_path_expected`, `data_path_actual`, `data_path_verified`, `data_path_source`, `data_path_file`, `data_path_old_file`; M-2986, M-3001/M-3002, audit-cp M-3037): MMC on PC-2 passes `-dataPath "ModData\<pack>"`, while MMC v1.1.0.7 + EA AntiCheat on PC-1 starts a plain `"Madden27.exe"` and writes `<install>\datapath`, which the game **consumes** by renaming it to `<install>\datapath.old`. So the command line is one accepted source and the rename the other: `true` needs `datapath` **absent** and a fresh `datapath.old` naming the pack, never a still-present `datapath` (that is the vanilla shape M-3036 retracted four runs over). A readable command line naming another pack, an unconsumed/stale/wrong-pack record, or no record at all is `data_path_verified: false` and fails `applied_verified`; an unreadable command line on a fresh launch still falls through to the consumed-record check (JR, 2026-11-29, M-3052/M-3055), and is `null` only when neither read exists (an already-running game or a `mmc-reused` tree this run did not start). **The landing screen is the second signal:** `landing_screen` (`"modded"` for `FRANCHISE_LANDING`/`FRANCHISE_LIST`/a hub, `"vanilla"` for `MAIN_MENU`/`MAIN_MENU_RAIL`, else `"other"`), `landing_screen_name`, `landing_franchise_mod` and `landing_note`; the landing's OCR words are not a vanilla discriminator (the real modded landing carries `AUTHENTIC`/`PERSONA ENGINE`/`ONLINE LEAGUES`/`TEAM PASS` in its own header and tagline too, M-3067 HIGH-1), so the catalog screen alone decides and the consumed `datapath` record is the real proof. When the pack enables a `Mu_FranchiseOnly*` mod and the launch lands on `MAIN_MENU`/`MAIN_MENU_RAIL`, `applied_verified` fails naming the screen and the expected `FRANCHISE_LANDING`. **The start route is recorded too:** `launch_start` is `task:<name>` (`MU_LAUNCH_TASK`), `cmd-start`, `seat-agent`, `direct-exe` or `already-running` — M-3036 measured the task 7/7 modded against `cmd-start` 4/5 vanilla. The tuning loop launches on `task:Mu Madden Research Launch` by default (suppressed on a box whose `MU_PILOT_MACHINE`/host or `MU_BOX` says `pc2`) and pins repeats `>= 1` to repeat 0's process (§5.10, M-3052/M-3055, M-3067). The tuning loop voids an iteration on a `false`/`null` data path, a non-modded landing, or a repeat that relaunched the game (§5.10). | Refuses a `--timeout` that is not a finite whole number of at least 10 s, a `--launch-grace` that is not a whole number of at least 10 s, a `--load-stall` under 60 s, an `MMCModManager.exe` that is already open, and any failed preflight check (§5.7: a stuck `criticalOffline` client with no window, a dead EA session, a saves folder that is missing or unlistable, a requested save that is not in it, a pack the manager does not hold — and, after it, a stale helper the clear could not end). A missing EA Desktop and offline mode are **reported, not refused** (D38). On the direct route it also refuses, before any key or start and under `--no-preflight` too, an exe that is not on disk, a manager config or `ModData` tree that cannot be read, an empty tree, and an applied-pack identity that is missing or names another pack (§5.4). Stops as Stuck/Unknown with the screenshot if no menu comes up within `--timeout` (300 s, shared by the window and menu waits), and as Stuck naming the screen when the pre-menu frame has not changed for `--load-stall`. Before 2026-11-11 it only waited, so a cold start on Mu Test stopped Unknown with the splash on screen. Refuses an unsafe unrestored park before anything starts. |
| `clone-save [--from CAREER-WEEK1] --to CAREER-TUNE-<name>` | Copies the save file inside `MADDEN_SAVES_DIR` (from the environment or `.env`; default `/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/`). The copy goes through a temporary file that isn't named `CAREER-*` and gets a fresh mtime, so it lists first; it is then capacity-pruned (`pipeline/save_reader/prune_capacity.mjs`, `Highlight` 3,200 rows → 512, freeing 596,736 bytes of the 20 MiB unpacked window — the result carries `pruned` and `prune`, and a refused prune keeps the plain copy with a printed warning), so it is listed first. An existing `CAREER-TUNE-*` file is replaced. The copy's own sha256 is recorded as that clone's first guard record and on the receipt (`save_sha256`, §5.9), so the first run against it compares with what the copy actually wrote; if the registry cannot be read the copy is still made and the receipt carries `save_sha_error` instead. | Refuses a destination that isn't `CAREER-TUNE-<name>`, names with path characters, a missing source, and source = destination. It never writes any other file. A `CAREER-MU*` destination is refused with its own message: that class is the canonical franchise, driven **in place**, and a clone would keep the real LeagueID inside the watcher's `CAREER-MU*` scope (P7-00e). |
| `sim-season --save CAREER-TUNE-<name> [--managed] [--franchise TUNE-<loaded> \| MU<loaded>] [--to "week N" \| regular-season-end \| playoffs-end] [--no-quit] [--allow-changed-save]` | Loads the tile, reads the week, sims one week at a time until the target, creates a savepoint (Tab), and quits to the franchise list. `result.json` holds the start and end week, the weeks simmed, the minutes, whether the save and `-AUTOSAVE` were written (by mtime), and `managed`; when `--franchise` is passed, it also records `franchise_verified` (`true` only when the persisted confirmed tile, hub header, and save header were all read and agreed, matching `boot-game` N2) and `franchise_missing` naming any unread check (`tile`, `hub_header`, `save_header`). `week N` means the header reads WEEK N (1–18). `regular-season-end` runs until the header leaves `WEEK N` — a PRESEASON start continues through its stages until the save itself reaches the regular season, and an OFFSEASON start is refused (M-4403 F4) — and the end is **proved, not assumed** (audit-cp M-3147 LOW-1, tightened by M-3177 R1 and audit-c1 M-4403 F2): two proofs hold it and both must pass — the last regular-season header the run itself read is week 18, **and** `start_week + regular-season advances >= 19`, because one advance is one week and a season that began at week S cannot be over before it has passed week 18 (a run that started past the regular season is exempt; stages before week 1 are not weeks, so a PRESEASON start counts only the advances it took in the regular season; `start_week` comes from the save's own header — `_save_header(save_path)` on the load path so a run-ahead autosave is not trusted (M-3316 LOW-10), `_latest_save` on the in-place path — with the hub header only as the fallback, M-3228 F2). A phase word that arrives earlier hands back naming all three instead of reporting a season that was never simmed: the v1 baselines' `ok` / `WILDCARD` / `weeks_simmed 13` (their saves sat at **week 16**, 240 of 272 games played) and `d48-rb-route-probe/iter_0000/pilot_1`'s week-13 hub read as `WEEK 18` one advance after `WEEK 12` (4 + 10 advances, so the header proof alone accepted a six-week jump) both hand back. All complete runs on disk satisfy the arithmetic (the 2026-11-30 replay's start/weeks pairs are 1+18, 2+17, 3+16, 4+15, 6+13, 12+7 and 14+5 — every one 19), and the known partials fail it (4+10, and 4+13 for each v1 baseline). `playoffs-end` runs until an offseason header. Post-season screens aren't catalogued yet, so it stops as Unknown there. A 30-week cap stops runaway loops. **`--managed` is the managed-save allowance (P7-00e, JR 2026-11-12):** it accepts a `CAREER-MU*` save as an explicit second class and allows that save's own tile on CURRENT FRANCHISES for the run, so the 2026–2033 CPU era can advance the canonical `CAREER-MU2026`; the flag also lifts the TUNE-only quit guard for the job's own quit, since a managed save must quit to write its autosave and close the franchise for the league office. An in-place `--franchise` must be the save's own tile and the quit lift applies only when the loaded franchise is that tile (F1). | Refuses a save that isn't `CAREER-TUNE-*` (a `CAREER-MU*` save without `--managed` gets its own message; `CAREER-MUBASE` is refused even with the flag because it is the hash-pinned baseline, P7-00a), an **OFFSEASON start** (JR's ruling, 2026-12-10, M-4403 F4: nothing is loaded or pressed — the pilot never sims through the offseason), a running `pipeline.watch_save` (checked honestly since 2026-11-12: `ps -eo args` is read and only a python interpreter whose own argument is the module — `python3 -m pipeline.watch_save`, `python3 …/pipeline/watch_save.py` — counts, so an `opencode run` prompt, an editor or a `grep` that merely names it no longer refuses every job; check-d, M-0855; `pgrep -f` matches itself — `--managed` does **not** change this), a managed in-place `--franchise` that isn't the save's own tile, and a save file missing from the saves folder. Stops as Forbidden if a franchise is already open and isn't known to be `TUNE-*`: a managed run drives the loaded `MU*` franchise in place with `--franchise MU<same tile>` (any other tile is refused), and never quits a franchise it wasn't told to drive. Stops as Stuck if a week doesn't advance or the header can't be read. |
| `advance --save CAREER-TUNE-<name> [--franchise TUNE-<loaded>] [--year Y] [--no-quit] [--allow-changed-save]` | Advances **exactly one stop** (one regular-season week, one playoff round or one offseason stage) under the **save-first authoritative-file rule** (T-22, M-5328): press advance → quit to the franchise list → read `<save>-AUTOSAVE`'s own header → decide → copy. **The before-stop is the named save's own header** (`_save_header(save_path)` — the file the game itself loads), never an `-AUTOSAVE` that runs ahead of it (M-3276 MED-3) and never the hub's OCR week. On a live run a named save that exists but does not parse has no authoritative before-stop and stops `Stuck` (`before_unreadable`) **before any press**; the hub-header fallback is **dry-run only** (audit-c5 F2, M-5468). An in-place `--franchise` run also requires a confirmed tile record (`loaded_franchise`); with no record the advance refuses before pressing (`no confirmed tile for <tile>; load it with \`advance --save\` (no \`--franchise\`) or \`boot-game\``; audit-c5 F1). The advance keeps the pilot's actual loaded identity — the `--franchise` flag is never written into `loaded_franchise` — so a refused call leaves the identity unchanged and a retry on the same Pilot stays refused. The tile identity and the live named save's own header are proved before any key, including the draft-week `Z` tab walk (`DRAFT` tab with no `GAMEDAY`): a missing/mismatched record or an unreadable live named header stops with zero keys, sims or copies, while a confirmed tile and readable named save still `Z`-walk to `DRAFT_HUB` and call `_simulate_draft` (audit-codex-5 M-5640 F1). A crossed `--save`/`--franchise` pair (`tile_name(save)` ≠ `tile_name(franchise)`) is refused before any key, sim or copy, independently of machine preflight (`--no-preflight` cannot bypass it); `jobs.franchise_refusal` is the one shared rule for `advance`, `sim_season`, `watch_game`, `boot_game` and the stepped engine (`step-start`/`step-do`), and a stepped `advance --mode` session started in place without a persisted confirmed tile record refuses `sim-chunk` before any key (M-5756/M-5898 MED-1). After the press (`_sim_one_week` / `_simulate_draft`, with every hard guard: hub only, never press blind, the `_sim_one_week` Back-recovery guard) the job **quits first** (`pilot.goto("FRANCHISE_LIST")`, QUIT_CONFIRM → YES, never EXIT_MADDEN, quit guard unchanged) so Madden flushes its autosave; `--no-quit` reads the autosave the sim wrote and stays. **The autosave's own header is the only authority for the after-stop** (`_save_header(auto_path)`); the hub header is captured once after the sim as `hub_read` evidence only and never stops or decides an advance (the hub-header fallback is dry-run only and records `stop_source: "hub_ocr_fallback"`). **`_save_first_verdict` decides before any copy**: the autosave wins only when the named save's file stamp **and sha256** did not move during the advance, the autosave header parses and is not the before-stop, the autosave **was written during this advance** (its stamp/sha moved from before the press; a leftover file ahead is refused as `autosave_not_written`; audit-c5 F3) and an unchanged, missing or unreadable autosave is re-read over `SAVE_SETTLE_LOOKS` × `SAVE_SETTLE_POLL` (3 × 2.5 s through the pilot's own clock; audit-c5 F4b settles a transient unreadable file too), the autosave is newer than the named save when both exist (a stale autosave is never authoritative), and its stop is the **immediate expected next stop** (`_is_expected_next_stop`: weeks 1–18, playoff weeks 19–21, `PRO BOWL` = 22, Super Bowl = 23, `23 → OFFSEASON 0`, offseason `STOP_ORDER`; M-3523/M-3524) and never backwards on the save headers (`_week_goes_backwards`; M-4441 F4). After the settle the autosave is hashed and its header re-read (a change while judging stops `Stuck`), and the copy checks the judged bytes (audit-c5 F4a): `replace_with_copy(..., expected_sha=…)` verifies the temp file's sha before `os.replace` and a changed autosave raises `SaveCopyChanged` (temp removed, named save untouched); after the replace the named save is re-read and must hold the judged after-stop. Only then is the autosave copied over the named save (after the last read, M-3276 HIGH-2/M-3282 HIGH-2) and `written: {"save": true}` recorded; **any failed condition stops `Stuck` and leaves the named save at its before-stop untouched** (unchanged, jump, backwards, unreadable, missing, stale, not written by this advance, judged-bytes mismatch or a named save rewritten during the advance). The advance's load check is save-first too: `_verify_loaded_save_first` keeps the tile-identity check (`_verify_loaded_tile`, `franchise_verified`/`franchise_missing` still reported) and the named save's own header is the authority, so the hub OCR header never stops an advance — this deletes the 262/285-stop right-save class on the advance path while `sim-season`/`boot-game` keep `_verify_loaded`. **`--year Y`** (audit-c1 M-4446 run-driver MED) refuses a named save whose own header names another year — before the sha guard, the preflight or any key — so a resumed year loop cannot walk the next season under the last one's label (M-4438); `engines/tuning/season_loop.walk_season(year=…)` passes it to every advance, and `jobs.require_season_year` is the same guard for a driver's own entry. Advancing from `PRO_DAY` lands on `DRAFT` (`DRAFT_HUB`) and stops without simming the draft; the next `advance` sims the draft itself to `RECAP_UDFA`. The stop's reason names the two save reads (or, when the hub is known, `the hub moved to 2026 WEEK 2 but the save stayed at 2026 WEEK 1 after 3 settle looks`). `result.json` holds `from`/`to` stops from the save headers, `stop_source` (`save_first` or `hub_ocr_fallback`), `hub_read` (evidence only), `settle_looks`, `from_screen`/`to_screen` (`to_screen` is the post-sim landing before the quit), and whether the save was rewritten; with `--franchise`, it also carries `franchise_verified` and `franchise_missing` (`tile`, `hub_header`, `save_header`) using `boot-game`'s full three-source check. In the offseason the hub often carries no phase word, so the stop is the save's own `week_index` named from Madden's eight stops (`STAFF`, `RE-SIGN`, `FA_PREP`, `FREE_AGENCY`, `COMBINE`, `PRO_DAY`, `DRAFT`, `RECAP_UDFA`); an advance that leaves that stop unchanged is a Stuck, not a success. | Same refusals as `sim-season`. Stops Unknown with a screenshot on a screen it has no advance route for. |
| `watch-game --save CAREER-TUNE-<name> [--to kickoff\|halftime\|supersim] [--hold-seconds N] [--pack P] [--franchise TUNE-<loaded>] [--ready-token T] [--record-seconds N] [--no-quit] [--allow-changed-save]` | **Starts a season game** (the one job allowed to, VISUAL_MOD_CHECK_PLAN §2.5): loads the clone, presses `PLAY SEASON GAME` through the pilot's policy (the catalog's `HUB_GAMEDAY` still confirms `ADVANCE WEEK` alone), walks the pregame pivot, READY and the ~61 s measured unattended intro (READY → kickoff, 2026-11-13; the older "~40 s" was S-1's smaller number), holds Space 1.5 s to kick, then **presses nothing** for `--hold-seconds` so a caller can record. Immediately before that hold it writes `ready.json` (anchor, route, last screen, clock, hold deadline, pid, `--ready-token`) — the caller's only readiness signal. With `--franchise`, `result.json` carries `franchise_verified` (`true` when a persisted live tile record matched `--franchise`, `false` when unrecorded; tile-only because `watch-game` reads no hub or save header). `--to halftime` walks the supersim halftime recipe: pause → SUPER → JUMP FORWARD → NEXT QUARTER → CHANGE OF POSSESSION ×2 → JUMP TO NEXT PLAY until the scorebug clock reads 1–19 s in Q2 → Backspace to the measured landing (`GAME_PLAY_CALL`, or `PAUSE_MENU` in the alternate variant, where only a verified RESUME is confirmed) → re-read this game's Q2 clock (the bottom Broadcast Ticker is never read, F12) → the half's last snap → one post-snap look, then writes its ready marker (whose `screen` is now the post-snap screen, with `show_observed: false`) and holds through the halftime show; the clock is the resume cue, and 0:00 (the half already over) or any unreadable/out-of-window clock stops as Stuck. `--to supersim` kicks off, opens SUPER SIM, writes a ready marker whose screen is `SUPERSIM_MENU` and holds there. It calls no other play (an offense drive is simmed, never played). Leaving, it quits the franchise outside a game through `advance`'s path, and in a live game through the pause menu's QUIT GAME and the measured `EXIT GAME` modal, confirming only `YES - EXIT TO MENU` (JR, 2026-11-12: a `TUNE-*` clone may have its game quit); a hold that ends on the supersim screen backs out with Backspace first and is ready for either measured landing. A game that started on the **receiving** side takes no key and waits for the automatic play call. `result.json` carries the route (`kickoff` or `supersim`), the clock it stopped at, the pack, whether `<save>-AUTOSAVE` was written, `quit_route`, and — with `--record-seconds N` — the `record` block of its own chained capture (`capture.capture`, 1–600 s, started on `ready.json` before the hold and stopped when the hold ends). | Refuses a save that isn't `CAREER-TUNE-*`, a running `pipeline.watch_save`, a `--to` outside kickoff/halftime/supersim and `--hold-seconds` outside 1–600. Stops as Stuck on a clock outside the window (including 0:00), an unreadable clock, a landing after QUIT GAME that is neither its confirmation nor CURRENT FRANCHISES, and a pause menu it cannot reach. |
| `boot-game --save CAREER-TUNE-<name> [--to pregame\|kickoff] [--pack P] [--franchise TUNE-<loaded>] [--managed] [--no-launch] [--timeout S] [--launch-timeout S] [--park-saves] [--direct-exe PATH] [--allow-changed-save]` | **Boot straight into the user's game (P8-12, V2 §8 route 2):** launches with the pack (unless `--no-launch`) through the `launch` job's own start-and-cold-boot half, loads the save's own tile, checks the hub is a regular-season game week that matches the save, opens GAMEDAY → PLAY SEASON GAME, and stops on the pregame readiness screen (`--to pregame`, default) or, after pressing READY, waits out the blue EA SPORTS / MADDEN 27 loading wipe and stops on the very first opening-graphics frame (`--to kickoff`, D29 Q2; or on `GAME_KICKOFF`/`GAME_KICKOFF_RECEIVE`/`GAME_PLAY_CALL` if visible graphics are skipped). **It never kicks off, calls a play or snaps the ball** — its last key is a menu one — so JR plays from there. `result.json` carries `screen_checks` (cold-boot, load, game-week, gameday, pregame/kickoff; with `--franchise` on `CAREER-TUNE-*`, a `franchise` check whose `verified` is `true` only when the persisted confirmed tile, hub header, and save header were all read and agreed, with `missing` naming anything unread), the clock and `football_key: none`; the load check's `solo` says whether the one-tile read found the tile or the walk did. The last confirmed franchise tile persists in `data/pilot_runs/.loaded_franchise.json` tied to Madden's process identity (`FRANCHISE_LIST`, main-menu screens, and cold boots clear it; a stale or unidentified Madden process reads as unknown and unverified). A timeout or an unrecognised screen is the designed **hand-back to JR**: it stops pressing, writes `handback.json` (where it stopped, the screenshot, the reason, what JR does next on that screen, and the `park` block with its restore once the saves are back) instead of `stop.json`, and reports `status: handback` (exit 2); `Forbidden` and safety `Stuck` stops still stop (`stop.json`, exit 1). `--park-saves` (§5.1) parks every other save first and restores it on every path. **`--launch-grace`** (default 60 s) shortens the launch wait once the Mod Manager has exited with no Madden window: that is EA Desktop dropping the hand-off, so the hand-back names the EA client and its helper logs in `launch_diagnosis` instead of waiting out the rest of `--launch-timeout` (§5.4, M-1783). **`--launch-stall`** (default 240 s, at least 30) is the manager-alive counterpart (§5.5, M-1838): a manager that stays alive without writing anything for that long is waiting on its own prompt — most often the elevated symlink step — and the hand-back names the elevation to approve instead of waiting out the launch budget, or names the window MMC/EA/an anti-cheat launcher has open when one is visible (`launch_stall.dependency_windows`; a person is needed there and the pilot presses nothing outside Madden's window). **`--timeout` caps the pre-READY chain only (GAMEDAY to READY)** (D29 Q3, P8-12 F6): every pre-READY wait takes only what is left (`_chain_budget`), the GAMEDAY hop keeps the caller's 90 s so a single swallowed Tab still has its retry, the press groups between waits are refused once the budget is spent, and re-checked after the highlight that moves the border, so **no confirm is sent at or after the deadline** — and the spent-budget hand-back takes one look first so its `screen` names the screen the game is really on. Post-READY `--to kickoff` gets its own fixed `BOOT_INTRO_TIMEOUT` (`120 s` allowance; measured ~87 s READY → opening/kickoff live on 2026-11-14), so both `--to pregame` and `--to kickoff` share the 10 s `--timeout` floor (`KICKOFF_MIN_TIMEOUT` gate retired). **`--launch-timeout` is the launch half's own budget** (audit-h5 F2): the window and first-menu wait of the cold boot, at least 10 s and one number, because a pack switch copies ~4.3 GB of ModData (~6 min) before Madden's window exists and the old fixed 300 s gave up mid-copy. | Refuses a save outside the two classes (`CAREER-TUNE-*`; `CAREER-MU*` only with `--managed`, never `CAREER-MUBASE`), `--franchise` on `CAREER-MU*` (D29 Q1: managed saves must be loaded from the tile so the week check runs on the real tile), a running `pipeline.watch_save`, a `--franchise` that isn't the save's own tile, a `--to` other than pregame/kickoff, a `--timeout` under 10 s, a `--launch-timeout` or `--launch-grace` that is not a whole number of at least 10 s, a `--load-stall` under 60 s, and a missing save file before it launches anything. `--load-stall` (§5.7) hands back when the game's pre-menu frame stops changing, with `load_stall` (seconds, screen, signature) on `handback.json`, and the preflight (§5.7, `--no-preflight` to skip) refuses a doomed boot in seconds with its answers on `result.json`. **`--direct-exe PATH`** (§5.4) runs the launch half on the direct route instead: the applied pack is proven before a key (manager config, a nonempty `ModData/<pack>` under the exe's install, and `datapath`/`datapath.old` naming that same pack), `Madden27.exe` is started itself (no `EALauncher`/RTP hand-off), the two EA preflight rows are `skipped`, and `result.json` records `launch_route: "direct-exe"` with `launch_caps` — including on a refusal that lands before the launch, so a refused direct boot is never read as an MMC one. Stops as a safety `Stuck` (`stop.json`, exit 1 — never handed back) when a hub header reads a different week or year from the save, or when `--franchise` disagrees with the persisted confirmed tile in `data/pilot_runs/.loaded_franchise.json`. Hands back (not a stop) on a timeout, an unknown screen, a bye week or a non-game phase, or a save whose own header is not a regular-season week (PRESEASON, OFFSEASON, or WEEK with no week number — Madden labels a preseason week "2027. WEEK 1" just like a regular-season one, so only the save tells them apart). |
| `restore-saves [--manifest PATH]` | The crash-recovery half of `boot-game --park-saves` (§5.1): moves every save a park folder holds back into `MADDEN_SAVES_DIR`, byte for byte, and writes the park's `restored.json` completion marker. Without `--manifest` it restores the newest unrestored park under the saves folder's sibling `Mu Saves Parked/`; `--manifest` takes a park folder or its `manifest.json`. A clean folder is a no-op, and a park already restored is too. `result.json` carries the names that came back and the before/after counts. | Refuses while `pipeline.watch_save` runs (its folder scan would see the parked state), a manifest that is missing a file it records, and a destination file that already exists in the saves folder — before moving anything, naming the file (`not overwriting`). A failure part-way re-parks what it moved and names the file that failed. Never deletes or overwrites. Every pilot job that touches the saves folder (`launch` included) runs the same restore at start-up (`recover_park`), so a crash is usually repaired by the next run. |
| `catch-up --save CAREER-<name> [--to-week N] [--dsn ...]` | The NFL weekly mirror's catch-up (NFL_WEEKLY_MIRROR_PLAN.md §2.12), the one job that drives the **real** franchise. Each loop loads the franchise, sims exactly one week (`_sim_one_week`), checks the save's own week moved by exactly one (R4c), quits to the main menu so the franchise is closed, copies Madden's autosave over the named save, and waits up to `CATCH_UP_WRITE_TIMEOUT` (15 min, polling every `CATCH_UP_POLL`) for `nfl_mirror_weeks` to read WRITTEN for the save's new week. One ntfy line per week, then the summary. It stops with `stopped_because` `live` at the first week that is not CATCH_UP, or `to-week` once the save reaches `--to-week` (the weeks before it are simmed), and as Stuck on a FAILED or never-written mirror week, a sim that moved two weeks, or a loaded save that reads the wrong week. It allows exactly its own save's tile on CURRENT FRANCHISES for the run (the catalog otherwise permits only `TUNE-*`). | Refuses a `CAREER-TUNE-*` clone, a `pipeline.watch_save` that **isn't** running (the reverse of `sim-season`), `nfl_mirror_settings.enabled` false or unreadable, a save week that isn't CATCH_UP for `real_state`, an unreadable save week or `games.csv`, and a save missing from the saves folder. `--dsn`, else `DATABASE_URL`, else the active franchise names the mirror database. |
| `set-setting --path "A>B>Setting" --value V` | Walks the path by OCR labels. Each hop needs a catalogued screen with the label in its `confirm_ok`, and the highlight moved onto the label. Then it presses Right on the last label until its row reads V, and goes back to where it started. | Stops as Unknown on any screen or label that isn't catalogued. No settings screen is catalogued yet. **Needs a main-menu Settings route:** vanilla, or Mu Base with Mu Franchise Menu 1.1. Mu Test (Mu Franchise Only) has no main-menu Settings (audit-2 L2, 2026-11-11). |
| `verify-mods --check <name>` | Runs `tools/madden_pilot/checks/<name>.py`'s `run(pilot)` and returns pass, fail or unknown. `first_down_line` is a stub that returns unknown until a pre-snap screen and its route are catalogued (its docstring says what it needs). | Refuses names that aren't plain module names. |
| `quit [--franchise TUNE-<x>] [--allow-quit]` | Hub → QUIT_CONFIRM → YES → franchise list. Does nothing on the franchise list. From a `boot-game` hand-over the route **stops on the readiness screen or the card with no key** (2026-11-18, builder-64): it used to Back `GAME_PREGAME_READY` → `GAME_PREGAME_PIVOT` → hub → dialog (measured 2026-11-12, `p4-03-ebx`), but audit-codex showed that second Back is the press M-1801 measured simming a week in memory, and a quit could then write the autosave — so the card has no exit and `quit` reports `status: stopped` with no key, and JR closes the game instead. From the title or the cold-boot splash (`OMADDEN±27 / PRESS ANY BUTTON / PROFILE UNAVAILABLE`) it presses the title's own control through to the main menu and walks the catalogue to CURRENT FRANCHISES (`TITLE_SCREEN` → `MAIN_MENU` → `FRANCHISE_LANDING` → `FRANCHISE_LIST`), reporting `quit: false`, `loaded: false` and `quit_route: "title"` — nothing was loaded, and EXIT MADDEN's YES is still never chosen, so Madden is not closed (LV2's route, JR 2026-11-13, M-1413 §1). **The boot screen has to hold over `BOOT_HOLD_LOOKS` (3) looks before that route is taken**, because a saved frame taken with a franchise loaded reads as the title for seconds after a quit-game (`EASPORTS / O MADDEN$27`, measured 2026-11-13): when it turns out to be a hub the normal franchise route runs and `quit` is true. Space on `TITLE_SCREEN` also needs the prompt on the frame (`confirm_needs`: `PRESS ANY BUTTON` / `PRESS BUTTON` / `PROFILE UNAVAILABLE`), so a logo-only frame gets no key and the job stops naming the missing prompt (audit-11 LV2 finding 1). With `--franchise`, `result.json` also carries `franchise_verified` (`true` when a persisted live tile record matched `--franchise`, `false` when absent; tile-only since `quit` reads no save header). | Stops as Forbidden unless the franchise is `TUNE-*` (the hub doesn't show it, so pass `--franchise`) or `--allow-quit` (after JR says yes). |

**Stepped, or one shot.** `watch-game`, `sim-season` and `advance` are **stepped by default**
(PILOT_STEP_ADVANCE_PLAN §8 D3=A): with no flag, one invocation runs one bounded step and writes
`handback.json`, leaving the screen to the agent. `--step` is the explicit spelling of that
default; `--resume DIR` continues the run already in that directory (its `step_state.json` is
reloaded, so `steps/` numbering and `last_known` carry on); and `--auto` runs the job's whole
measured route in one process — the same route primitives the step verbs drive (`sim-chunk`
calls them too) — to `result.json`, which is what the batch callers pass
(`engines/tuning/season_loop.py`, `engines/tuning/supersim_loop.py`, `tools/mod_check/runner.py`).
`--auto` is not a promise to press through anything: an unreadable selection, a clock it cannot
trust or a screen it has no route from still stops the loop with `handback.json` and exit 2, so an
agent resumes the same `--run-dir`. `--boundary action|clock|play` (default `action`) is recorded
in the session; the handlers today act on one action per call, so `clock` and `play` only change
the note in `step_state.json` until the clock-boundary rule is measured. `boot-game` and `catch-up`
keep their own long-form behaviour. §5.3 is the whole contract.

`--dry-run` replaces the Windows driver with `ScriptedMadden` (in `__main__.py`), a fake Madden built from the catalog:
- each screen shows its `all` words, its first `any` word and its options;
- each exit's last step leads to its target;
- loading a tile, Proceed, NEXT WEEK (three Coach Progress tabs) and Tab are scripted;
- after week 18 the header reads WILD CARD, and the next NEXT WEEK opens an uncatalogued screen;
- `catch-up` uses a fake mirror that reads `nfl_mirror_settings.enabled` true and every week WRITTEN, and turns the week mode LIVE after week 18, so an unqualified dry run stops at the first LIVE week;
- `boot-game` starts the fake on `BOOT_SPLASH`, so its dry run presses through the cold boot, and the fake records every key with the screen it was pressed on (`key_log`), so a dry run can prove no key was sent to an in-game screen.

It prints the route summary and every look and key. It launches, copies, presses and sends nothing, and it warns if the watcher is running (or, for `catch-up`, that a live run would refuse because it is not).

Not done automatically: killing Madden. `kill` exists in the driver, but no job calls it. A save half written by a killed Madden is worse than a stuck run.

### 5.1 Parking the other saves (`boot-game --park-saves`)

`boot-game` normally has to *find* the save: it walks CURRENT FRANCHISES, reads the bordered tile's
name and OCRs it. That walk is where the fragile findings came from — `CAREER-TUNE-P4A`'s tile reads
`TUNE-UA`, a lost arrow once opened the previous save, and the list keeps stale tiles until a round
trip. JR's idea (2026-11-13): if **only the target save is in the saves folder**, there is one tile to
load, so there is nothing to search for. `--park-saves` does that.

**What it does.** Before launching, every entry in the saves folder (`MADDEN_SAVES_DIR`, default
`/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/`) **except the target save and its
`<save>-AUTOSAVE`** is moved by an atomic rename into a sibling folder
`<saves>/../Mu Saves Parked/<YYYY-MM-DD_HHMMSS>/`, with a `manifest.json` recording each name, size and
mtime plus which save the run targets. The parked folder is the home of all the other saves; the saves
folder temporarily holds only the one being booted. The load then reads the one tile's name and its
border instead of sweeping the list — but it still **reads** the name and the hub week and checks them
against the save, because the OCR read is the safety net, not the search. The list's own chrome is
never read as a tile: its title, the create button (Windows OCR renders it `CREATENPWLEAGUE` on the
captured frame) and the `ACCEPT DELETE BACK` footer along the bottom strip are excluded by name, so a
real frame's `BACK` no longer looks like a save the park forgot. If the frame shows any tile the park
did not leave behind, the load falls back to the normal walk and `result.json`'s load check records
`solo: false` — the flag says what the load **did**, not that a park ran. A folder that already holds only
the target is a no-op (no empty park folder is made).

**Always restored.** The park is put back in a `finally` on every path — success, a hand-back, a
refusal after the launch, an exception — and the run's `park.json` (and `result.json`'s `park`) records
the manifest, the files moved and the restore's counts. A hand-back's `handback.json` carries the same
`park` block, restore and all: it is written when the run gives up and rewritten after the restore, so
the file JR reads says whether the saves are back. If a restore fails, the run prints and sends its own
alert naming `restore-saves`: Madden cannot see a parked save folder, so that is never silent.

**If the run is killed, the saves stay parked until `restore-saves` runs:**

```bash
python3 -m tools.madden_pilot restore-saves                # the newest unrestored park
python3 -m tools.madden_pilot restore-saves --manifest "/mnt/c/.../Mu Saves Parked/2026-11-13_043000"
```

It moves every file back byte for byte and writes the park's `restored.json`. A park is "unrestored"
exactly while its `manifest.json` has no `restored.json` beside it. Restoring never deletes or
overwrites: a destination file that already exists, or a manifest entry in neither folder, refuses the
whole restore with the file named, before anything moves. A restore that fails part-way re-parks what
it already moved and names **the file that actually failed**. A park whose own partial move could not
move every file back is never marked finished either: only a park that completed is `restored.json`,
so those files stay visible to the next start-up and to `restore-saves`.

**Start-up recovery, always on.** Every pilot job that touches the saves folder (`launch`, `boot-game`,
`sim-season`, `advance`, `watch-game`, `clone-save`, `catch-up`) looks for an unrestored park before it
does anything, restores it and logs one line — **flag or no flag**, because a crash can leave the folder
parked while this run's opt-in flag is off. `launch` is on the list because starting Madden reads the
saves folder, so a half-parked folder must be repaired before the manager runs at all. If restoring is
unsafe it refuses and names the `restore-saves` command rather than launch into a half-parked folder. A
clean folder is one directory listing and prints nothing.

**Guards.** It refuses a target `save_name_refusal` refuses (`CAREER-TUNE-*`, or a managed `CAREER-MU*`
with `--managed`, never `CAREER-MUBASE`); while `pipeline.watch_save` runs (its scan of the folder would
see the parked state); a park an earlier run left unrestored (it is restored first, and a second park
over one is refused); a missing target save; and a rename that fails part-way (a file open in Madden,
say) moves back everything already moved and refuses with the file named — and if one of those files
cannot move back either, the park stays **unrestored** and names it, so the next run restores it rather
than losing sight of it. Nothing is ever deleted or overwritten, and the entry count is checked before
and after: only the target and its autosave may be left.

**Operational rule.** While saves are parked, **no other session starts a PC job** — the saves folder is
in a state no other run should read, and the park is written for one target. The `CLAIM · Madden PC`
already covers the machine; treat the park as part of that claim, and if a run leaves it parked, restore
it before releasing the claim.

**The default is opt-in on purpose.** `boot-game` does not park unless `--park-saves` is passed, so
today's behaviour is unchanged, and no other job parks at all. Flipping the default is conditional on
the start-up recovery above being in place and tested, which it now is
(`tests/test_madden_pilot_saves.py`, including `launch`); it waits on the live `--to kickoff`
acceptance **and JR's word after this fix's audit** — not on more code, and not on any session
deciding for itself.

### 5.2 Steering inside a game (`/steer`)

Getting to a moment worth inspecting — a halftime show, a quarter break, a replay wipe, a postgame —
is its own job, and the rules for it are measured, not guessed. They live in the `/steer` skill
(`.claude/skills/steer/SKILL.md`), and the pilot now carries the parts that need no judgement:

- **A broadcast segment plays only in live play.** A sim never plays it: a `CHANGE OF POSSESSION`
  or `JUMP TO NEXT PLAY` that reaches a quarter boundary skips the segment entirely (measured five
  times, 2026-11-13). So: fast-sim whole quarters, play-by-play to the **last ~30 s**, then the last
  snaps in live play. `jobs.sim_to(pilot, quarter, stop_before_s=30)` is that loop, and it **stops
  the run** if a sim crosses the boundary instead of pretending the segment played.
- **`SUPER SIM` exists only between plays** (JR). A pause menu without the row means the pause
  landed during a play: resume, wait for *that* play to end, pause again — `jobs._wait_dead_ball`
  and `sim.paused_mid_play` do it, and nothing presses a football key.
- **In-game presses are HELD presses** (0.4 s); a tap only moves the highlight. `Pilot.press`
  defaults by screen: the in-game screens (the pregame pivot included), and an UNKNOWN frame
  whose last known screen is in-game or which is a session's very first look — a fresh pilot can
  open on a replay wipe, a probe overlay or the pivot's hand-over, and a tap there does nothing.
  `sim.game_state` names `play_call` / `preplay` / `live` / `cutscene` /
  `kickoff` / `penalty`, and `sim.between_plays` is the gate every in-game press should wait for.
- **Possession** is the team under the `1ST & xx` marker (`sim.possession_side`), and the **sim
  speed** is the footer's `SPEED: …` (`sim.sim_speed`).
- **A half can stall at 0:02**: an expired play clock stops the game clock, so delay-of-game flags
  repeat forever (1st & 25 → 44 measured). The fix is a **CPU offence in live play with no presses at
  all** (measured 2:08 → 0:00 with the show playing). The sim's `Q` menu → `PLAY ALL DEFENSE` /
  `PLAY FULL GAME` also ends such a half, but those hand the CPU's snaps back to the game **as sims**:
  measured carrying Q2 0:32 to Q3 10:12 with **no show**, so they are only for a run that does not need
  the broadcast segment.
- **Capture the segment**: `capture.capture(dir, seconds=600)` from before the last snap through
  the return to play. A halftime show is over three minutes.

### 5.3 Stepping a run by hand (`step-start` / `step-do` / `step-status`)

A run can be driven one bounded step per CLI call instead of one long script. The engine is
`tools/madden_pilot/step_advance.py`, and the **run directory is the session**: every call reloads
`step_state.json`, so `steps/NNNN_<screen>` numbering, `last_known`, the loaded franchise and the
stop lock all carry across processes (and across an agent's turns).

```bash
python3 -m tools.madden_pilot step-start --mode watch-game|sim-season|advance --save CAREER-TUNE-X \
        [--to TARGET] [--run-dir DIR] [--boundary action|clock|play] [--hold-seconds S] \
        [--ready-token T] [--pack P] [--franchise TUNE-X] [--managed] [--dry-run]
python3 -m tools.madden_pilot step-do --run-dir DIR --action <ACTION> [arguments] [--dry-run]
python3 -m tools.madden_pilot step-status --run-dir DIR
```

`step-start` runs the safety checks **before** any look: `--mode` must be one of the three; the
save class is the job's own (`CAREER-MUBASE` always refused; `CAREER-TUNE-*`, or a `CAREER-MU*`
save only for `sim-season --managed`, and a managed `--franchise` must be the save's own tile);
a running `pipeline.watch_save` refuses; and a run directory that already holds a session
(`step_state.json`, or `steps/`) is refused, writing nothing, so a repeated `step-start` can never
overwrite a run's frames. Then it takes one baseline look (`steps/0001_…`) and writes
`handback.json` with `status: "handback"`.

| `--action` | Arguments | What one call does |
|---|---|---|
| `look` | — | One capture + OCR, plus clock and week; sends no input. |
| `wait` | `--seconds 1..30 [--until-change]` | Polls at about 1 Hz until the screen, the clock or the non-ticker `time_words` change, so a transient black/loading frame is not read as a `Stuck` stop. |
| `key` | `--key up\|down\|left\|right\|z\|c\|escape\|backspace\|pgup\|pgdn [--hold 0.1..2.0]` | One guarded key. Space and Enter are never accepted here — a label is only chosen through `confirm`. |
| `confirm` | `--target LABEL`, or `--allow-space --on-words W… [--hold S]` | Space, only on a label whose highlight reads back on that frame and that is in the screen's allow-list. `--allow-space` is the word-guarded form for the measured screens whose control has no OCR label (`GAME_PREGAME_PIVOT`, `GAME_PREGAME_PRIMETIME` and the `GAME_KICKOFF` hold): it presses only on a frame holding the `--on-words` and not the excluded words, at most 20 times a session — never on `UNKNOWN`, a named-label screen, a quit guard or a franchise load. On the card's `GAME_PREGAME_PRIMETIME` reading the words are `OVR` alone, because the frame that made it a separate screen is the frame whose `BACK` footer OCR missed, and `BACK` is the one word that must never be asked for there (M-1801). `PLAY SEASON GAME` only in `watch-game` mode; `EXIT TO DESKTOP` and `NO` are refused on a quit modal. A confirm on `FRANCHISE_LIST` also checks **what loaded**: the load check runs on whichever later step first reaches a `HUB_*` screen — `jobs._verify_loaded_save_first` in `advance` mode (T-22, M-5328: tile identity checked, save header authoritative, hub OCR evidence only) and `jobs._verify_loaded`'s year/week-against-the-save rule in `sim-season` — so it still fires when `PROGRESSION_WARNING` or a blank transition frame sits between the tile and the hub (a wrong save is a safety stop, `stop.json`), and an unreadable saves folder after Space is a safety stop rather than an argument refusal. **`CONTINUE` on `FRANCHISE_LANDING`** is the one new allowance (M-1907 option (a), builder-46): it is allowed only when this session's own save is **provable** — the persisted tile record names the same tile, or the landing card's own last-loaded label reads the save's name, its `<save>-AUTOSAVE` or its tile (`navigate.Pilot.continue_proof`) — and the hub it resumes is then checked by `jobs.verify_continued`: the header must read and agree with the save **and** with the card (a truncated autosave label, a header-less hub or another week is a safety stop, never a sim). Without a target it is refused exactly as before (`'CONTINUE' isn't an allowed confirm on FRANCHISE_LANDING`). |
| `dismiss` | — | Space on a dialog whose catalogued way on is a `dismiss` step and whose focused default is its only control — today `ACCOUNT_ERROR` ("Mods require being offline …", OK). Without it a stepped cold boot could not pass the MMC warning at all: its `confirm_ok` is empty, so `confirm` refused every label, and `key` refuses Space (M-1905; builder-46). The allow-list is the catalog's own `dismiss` exits, never a screen name in the engine; a screen without one is refused and presses nothing. |
| `goto` | `--target SCREEN [--max-steps 1..8]` | One bounded route burst; stops on arrival, a refusal, or any `UNKNOWN`/unreadable frame. |
| `sim-chunk` | `--kind week\|supersim-quarter\|supersim-cop\|supersim-play\|autosave-copy` | One logical advance unit (one week's FORCE ADVANCE + SIM AHEAD, one supersim jump, or one autosave copy), then a hand-back with the clock and week. A supersim kind waits at most `SIM_CHUNK_TIMEOUT` (30 s) for the sim to clear and hands back the frame the wait lands on — no Escape and no second pause wait after the budget — instead of the helper's 180 s blind block. Never a 320-press blind loop. `autosave-copy` (and `finish`'s copy) applies the save-first rule **in advance mode only**: in `advance` mode `_copy_autosave(save, folder, mode="advance")` copies only when the autosave is newer, both save headers parse, and the autosave's stop is strictly ahead of the named save's (unchanged, backwards, unreadable or stale is refused with a `why`; T-22, M-5328); `sim-season` and `sim-chunk autosave-copy` in the other modes keep the older copy-when-newer rule, including same-stop in-week progress (audit-c5 F5, M-5468). In `advance` mode the after-load check is `jobs._verify_loaded_save_first` (tile identity + save header; hub OCR is evidence only); `sim-season` keeps `jobs._verify_loaded`. |
| `write-ready` | `[--ready-token T] [--hold-seconds S]` | Writes `ready.json` (the mod-check driver's recording marker) with the current screen, clock and hold deadline; it takes the one look the marker needs. |
| `finish` | `[--no-quit]` | Quits cleanly (`_quit_game`, or `_leave_franchise` plus the autosave copy), writes `result.json`, and marks the session `done`: later key/confirm/goto/sim-chunk calls refuse. |

`step-status` never touches the PC: it returns `step_state.json`, `handback.json`, `result.json`
and `stop.json` as one JSON object.

**What the run directory holds.**

- `step_state.json` — `version`, `session_id`, `mode`, `phase`, `save`, `target`, `pack`,
  `managed`, `allow_play_season_game`, `step_count`, `boundary`, `status`
  (`active`/`handback`/`done`), `loaded_franchise`, `franchise_verified` (`true` when `--franchise` matched a live `.loaded_franchise.json` record at `step-start`, `false` when absent or `--dry-run`; omitted without `--franchise`), `last_known`, `last_screen`, `last_clock`
  (`quarter`, `clock`, `quarter_num`, `seconds`, `source`), `last_week`, `last_action`,
  `time_words`, `ocr`, `stopped`, `hold_seconds`, `ready_token`, `dry_run`, `history` (the last
  200 actions) and `updated_at`; a tile load's `pending_load_verify` (set by the `FRANCHISE_LIST`
  confirm, cleared when the hub it reaches has been checked against the save); rewritten
  atomically (temp file + `os.replace`) on every call.
- `handback.json` — a backward-compatible superset of `boot-game`'s hand-back: `status`, `kind`,
  `reason`, `screen`, `last_known`, `screenshot`, `step`, `next` (the legal `step-do` commands for
  that screen), `time`, plus `session_dir`, `mode`, `phase`, `target`, `last_action`, `clock`,
  `time_words`, `week`, `ocr` (`lines`, `highlight`) and `stopped`. Written whenever a step
  completes, hands back or pauses for an agent decision.
- `result.json` — a clean `finish` (or `--auto` reaching its goal) with `status: "ok"`. A scripted
  `--auto` job also keeps its own `result.json` when it stops, with `status: "stopped"` (a hard
  stop) or `"handback"`, and `handback.json` beside it.
- `stop.json` — **only** a hard safety block (a forbidden screen/time, a save-policy refusal, a
  watcher conflict). A non-safety observation stop (`Unknown`, `Stuck`, an unreadable selection, a
  clockless `GAME_KICKOFF_RECEIVE`) removes any stale `stop.json` and writes `handback.json`
  instead, so the agent keeps control.

**Exit codes.** `0` the run finished or the check passed; `2` `handback.json` was written
(`step-start`, `step-do`, and `--auto`/`--step` stopping at a boundary) — the same convention as
`boot-game`; `1` refused or a hard stop.

**Safety across steps** (`StepGuard`, re-validated on **every** call, not just at start): the save
class above; `watcher_running()`; the catalog's `never_select` and `forbidden_keys`;
`EXIT TO DESKTOP`/`NO` on a quit modal; `PLAY SEASON GAME` refused outside `watch-game` mode;
`dismiss` allowed only on a screen whose catalogued way on is a `dismiss` exit (`ACCOUNT_ERROR`), and
`CONTINUE` on `FRANCHISE_LANDING` only when this session's save is provable (see the action table);
and the stop lock — a `stopped` session refuses every action that presses a key or writes the marker,
allowing only the no-key `look`, `wait` and `step-status` (there is no leave path yet: whether a
stopped session may `finish` or `write-ready` is an open question for JR), and a `done` session
stays done through a `look` while input on it is refused without writing a new `stop.json`. A
stopped or finished session is never reopened by a later call.

`handback.json`'s `next` list names the two presses a stepped run has no option for otherwise: a
`dismiss` on `ACCOUNT_ERROR`, and, on `FRANCHISE_LANDING`, `CONTINUE` (the guard re-reads the frame
and refuses it when the save is not provable) beside `CREATE / LOAD`.

### 5.4 A launch that never gets a window (`--launch-grace`, `launch_diagnosis`)

A modded launch is two processes deep: `MMCModManager.exe` applies the pack and then hands the
launch to **EA Desktop**, which starts `Madden27.exe`. When EA drops that hand-off the pilot sees
nothing but an empty window query, and on 2026-11-16 that cost the run ~6½ of its 10 minutes: MMC
exited cleanly at ~13:36 and `--launch-timeout 600` kept the run waiting for a window that could
not come (board `M-1783`).

**The early hand-back.** `jobs._wait_window` is given the manager's own process poller when *this
run started it*. Once the manager has been **seen running** and is then **gone**, the wait keeps
looking for `MANAGER_EXIT_GRACE` seconds (60, `--launch-grace`) and then stops, saying that the
manager exited after handing the launch to EA Desktop and naming the EA client and its helper
logs. The boundaries are the point:

- it **never fires while the manager is still working** — a pack switch copies ~4.3 GB, and that
  is what `--launch-timeout` (default 300 s, up to ~600 s) is for;
- it **never fires before the manager has been seen at all** (a slow start is the launch budget's
  business, and a machine that cannot run `tasklist` reads a manager that is always gone);
- it **never fires when the window appears inside the grace** — a manager that legitimately exits
  after starting the game is the ordinary case, and it returns the window, not a stop;
- `--launch-grace` is validated like the other launch budgets: a whole number of seconds, at least
  `MANAGER_GRACE_MIN` (10), with `nan`/`inf`/`<= 0` refused before the saves folder, the manager or
  a key is touched.

In `boot-game` the stop is the designed **hand-back** (exit 2, `handback.json`); `launch` has no
hand-back path, so it reports `status: "stopped"` with the same reason.

**The diagnosis (`launch_diagnosis`).** When the wait fails, the stop carries a read-only,
best-effort tail of EA's own launch logs: the newest of `EALaunchHelper.log`, `EALauncher.log` and
`EADesktop.log`, reduced to at most 6 lines naming `GameLaunch` / `criticalOffline` / `RTP`, with
the file path and its mtime. The directory is `MU_EA_LOG_DIR` when set, else the Windows user the
saves folder already names (`…/Users/<name>/AppData/Local/Electronic Arts/EA Desktop/Logs`). It is
never a stop, never a key and never a write; a machine with no such directory simply omits the
field.

**Why not a pre-run "is EA launchable?" check.** Because the check cannot be made: a healthy and a
stuck EA client are not distinguishable by process or window presence. On 2026-11-16 the stuck
client had **no window at all** while being signed in, and the client JR restarted had one — but
nothing guarantees that, and the helper's own telemetry carried `"authenticated":false,
"criticalOffline":true` on a launch that **succeeded** at 18:59Z as well as on the ones that
failed. The evidence that settles it comes from EA's logs *after* the failure, which is what
`launch_diagnosis` collects; a pre-run probe would either pass a client that drops the launch or
block a client that works. **The states it can be read before the run are the ones EA writes down**,
and each is JR's own measurement: offline mode (read and reported under D38, §5.7's
`ea-offline-mode` — supported, not refused), a dead session
(`ea-session`: the client's own FSM left on `awaitingAuthentication` **and** a `"code":100105`
token failure after it — `has-auth:[false]` is **not** the signal, because every launch writes
it, signed in or not; M-2011, corrected by audit-c1 on `4739eadd`, M-2051/M-2064),
and the leftover `EALaunchHelper.exe` a failed hand-off leaves behind (`ea-helper`, same message).
None of them is a guess at launchability — each is a state the client itself records — and all
three pass with a note when nothing readable says anything.

**The direct route (`--direct-exe`, opt-in).** The other way out of the hand-off is not to use it:
MMC applies the pack once, and the job starts `Madden27.exe` itself (`cmd.exe /c start "" "<exe>"`,
from the game's own folder) with no `MMCModManager -launch` → `EALauncher`/RTP step, so the helper
that draws EA's splash is never started. It is **opt-in** because the launch it skips
is MMC's own, and it keeps every cap: `--timeout`/`--launch-timeout` still bound the window and
menu waits, and `--launch-grace`/`--launch-stall` are still validated and recorded — although,
with no manager to watch, there is nothing for them to observe on this route (§5.5).

**It proves the pack is applied, it does not trust MMC's selection** (audit-codex P1, 2026-11-18,
M-1995). The route runs no manager, so nothing applies anything for it: before a key or a start it
reads, from the supplied exe's own install, (a) the manager's `manager_config.json` holds the pack,
(b) `<install>\ModData\<pack>` exists and holds files (or `MU_MODDATA_DIR`'s root, the documented
override, when it is set), and (c) `datapath` beside the exe — or its older twin `datapath.old` when
`datapath` is absent — names
**that same** pack — the record the game itself reads (`docs/reference/NEWSROOM_PARALLEL_WEEK4_TIMING.md:24`,
`docs/reference/P4_06_SUPERSIM_TUNE.md:80`). The config's `SelectedPack` is explicitly not the
applied pack (`pipeline/mod_packs.py`), and two populated `ModData` folders cannot say which one the
game will read, so a missing or unreadable record is a refusal like a wrong one: "the pack MMC has
applied is `'Mu Base'`, not `'Mu Test'`". An unknown is a refusal on this route — an exe not on
disk, a config or tree that cannot be read, an empty tree, an unreadable `datapath`/`datapath.old`, or one that
names another pack — each with what to fix, and all of them hold under `--no-preflight`, because
this is the route's own precondition rather than the preflight's. The MMC route is unchanged: it
applies the pack as it starts, so unreadable evidence there stays `unknown` and passes. A leftover
`MMCModManager.exe` is still refused, because it races `ModData` — the state this route depends on.

**Paths work in both forms, on both seats** (audit-codex P2): `--direct-exe` takes a Windows form
(`C:\Games\Madden27.exe`, what the runbook lists), a WSL form (`/mnt/c/Games/Madden27.exe`) or a
relative path. One canonical local path (`jobs.local_path`, `C:\…` → `/mnt/c/…`, then absolute) is
what is stat-ed and what a Linux `Popen` is given as its `cwd`: the old code stat-ed the raw
Windows string (so a good exe read as missing) and passed `C:\Games` to `cwd` (which no WSL process
can enter). The start command always carries the **absolute, Windows-form** exe, because the child
runs inside the game's folder where a relative argument would resolve to the wrong file. A start
that fails names that exe and folder, never the Mod Manager the route does not start.

The receipt never has to be guessed at: `launch_route` is `"direct-exe"` here and `"mmc"` on the
normal route, with `direct_exe`, `direct_state` (exe on disk and its local form, pack held,
`ModData` files, the `active` pack from `datapath`/`datapath.old`), `launch_caps`, and — on a refusal that
lands before the start — the same route and caps, so a refused direct start is never read as an MMC
one. Its `applied` receipt is checked for completeness and extras but **without** the freshness
bound the MMC route applies (`applied.basis: "direct-exe"`), because this route applies nothing
itself: it starts the exe on a pack somebody else applied, and `direct_state` is what proves that
(M-2584). That is why a mod the pack does not enable is a refusal here too (audit-c1 F2 on
M-2588): with no freshness bound, a disabled mod still sitting in the tree is the one trap this
route has to catch itself. Whether a direct start survives Madden's own licence and EA checks is
the open question the live PC session answers; **this route has not been run live yet**.

### 5.4a The EA splash is dismissed, and its offline button is a guarded click (`--keep-splash`)

`EALaunchHelper.exe` opens its `EA Splash Screen` on **every** launch, and it is only dismissed by a
kill. The measured cause of the one that held a launch was an unanswered EA `This game requires
permissions` dialog (2026-11-19): the client's own logs were `authenticated`/`offline:false`
(`MADDEN_FAILURES.md` §7, M-2230). Offline mode is **supported** (D38, JR 2026-11-19) and is not the
cause: the splash is dismissed whichever mode the client is in, and offline mode needs no workaround.
Clicking it, Alt+F4 on it and pressing keys at it were the workarounds; **JR's rule (2026-11-19) is a
process kill instead** — no input into the game's window, so the UIPI wall a non-elevated key sender
hits cannot block it. **One button is the exception** (JR 2026-11-29): on a firewalled box EA cannot
connect, the splash's own `Continue with local data` is the only way to start the game, and that press
is a click with its own gates, described at the end of this section. It is off unless the box opts in.

Both launching jobs (`launch`, `boot-game`, and anything that calls them) do it in two halves:

1. **Before the start, after every refusal has passed:** `clear_splash_before_start` (called from
   `_start_madden`) looks for a helper **past its own 60 s watchdog** alive while `Madden27.exe` is
   not — a launch queued behind an earlier dead one, or (2026-11-19) behind an unanswered EA
   `requires permissions` dialog inside `EADesktop` itself. A helper **under** 60 s is a launch in
   flight (about 26 s to `Madden27.exe` on M-2230's receipts), as is a running `MMCModManager.exe`,
   and is left alone; a machine that can read neither the age nor the dialog does not guess. When a
   stale one is there it kills the two helpers **and `EADesktop.exe`**, which is what cleared the
   queue by hand that evening (M-2230). With no stale helper nothing is queued and the app is **left
   alone**, because it is what receives MMC's launch. It runs *after* the preflight, boot-game's save
   and sha guards and the manager-open check (audit-10 F3), so a run that refuses anyway kills
   nothing; a helper this run could not clear (an elevated one) is the **one post-clear refusal**,
   before anything starts.
2. **Once the game exists:** `_SplashWatch` rides the launch's own window-wait poll — no second
   wait — and on the first read that sees `Madden27.exe` (by exe name, never by window title) kills
   all three: `EALaunchHelper.exe`, `EALauncher.exe` and **`EADesktop.exe`**. The app is killed on
   JR's ruling: the game holds its entitlement, so there is no sign-in session to protect.
   `EABackgroundService.exe` (a service) and `EACefSubProcess.exe` (the app's browser child) are
   never killed, and the receipt names them as left with the reason.

**Every read and kill goes through the run's own driver** (audit-10 F1): the read is the driver's
`processes` verb (PIDs plus each image's start time), and the kill is its `kill` verb, so a
`--dry-run` reads and kills nothing at all and records `skipped: "dry run"`. A `taskkill` on a PID
that had already exited is recorded on `stale`, not raised, and the PIDs that died ride back on
`killed` (even on an error) — `killed` holds only names that were alive and returned a PID (F7,
audit-10/audit-c1).

`result.json` (and `boot-game`'s `handback.json`) carries **`splash`**: `prelaunch` (what was alive
before the start, what was ended, the helper's age, EA's last permissions-dialog reading, `queued`,
`prelaunch.uncleared`, and `skipped` — `"dry run"`, the game already running, a launch in flight, or
no stale helper), then `found` (alive when the game appeared), `killed` (with PIDs), `stale`,
`game_seen_at`/`dismissed_at`, `left`, and `errors` — a refused kill carries `access_denied: true`.
**A splash never fails a launch:** nothing to kill, an unreadable process list and a refused
(elevated) kill are recorded and the run carries on. `--keep-splash` skips both kills and still
records what was there.

#### The offline splash's `Continue with local data` (opt-in, PC-2 only)

A firewalled box (PC-2) cannot reach EA, so the shared RTP splash offers `Continue with local data`
and nothing starts until it is pressed. The guarded key path cannot press it — `find_window` acts on
`Madden27.exe`'s own window alone — so `_wait_window` carries a bounded `_OfflineContinue` on the same
poll, and the press is `win_agent click --screen --phrase "Continue with local data" --anchor
"Unable to connect" --anchor "EC:10610"`.

- **Off by default** (audit-cp M-2953 H2). It enables only when `MU_PILOT_OFFLINE_CONTINUE=1` **and**
  `MU_BOX=pc2`; anywhere else the receipt's `skipped` is `"not enabled"` (`skipped_why` names the
  reason) and no `click` argv is sent. PC-1 is online — its dialog never appears — and carries most of
  the agent terminals, so a press there could only be a misclick. Both keys are read through the
  pilot's `env()` helper (the process environment first, then the project `.env`), so the runbook's
  two lines may be exported **or** set in `.env` (audit-cp LOW-2).
- **The press is tied to EA's window** (M-2953 H1/M1). `win_agent` resolves the point through
  `WindowFromPoint` → `GetAncestor(GA_ROOT)` → `GetWindowThreadProcessId` and refuses unless that root's
  exe is on `EA_OWNED_EXES` and its title is `EA Splash Screen`; the anchor's own centre must resolve
  to the **same** root; and the point is re-resolved immediately before `send_click`. The whole-desktop
  OCR is bracketed by those reads, so the phrase in a chat window (measured 2026-11-29, the first live
  press landed in a terminal) is refused rather than pressed. The bare `--x/--y` route needs
  `--allow-point` and passes the same gate.
  - `EA_OWNED_EXES` is the **one measured** splash owner, `EALaunchHelper.exe` (all 48 `EA Splash Screen`
    receipts name it; audit-cp M-3045 LOW-1). `EALauncher.exe` and `EADesktop.exe` stay on `KILL_ALLOW` (the
    launch path ends them when it dismisses the splash) but were never measured owning that window, so a
    splash root from either is refused and the press is not sent — fail closed. `EABackgroundService.exe` and
    `EAAntiCheat.GameServiceLauncher.exe` are likewise unmeasured and are not on either list.
  - The `--title RE --phrase TEXT` route passes the same gate and the same pre-press re-check
    (audit-cp LOW-MED-2): it used to press any title-matched window once raised, so it could be aimed
    at a terminal; it is now splash-only. **The matched window's own exe and title are checked before it is
    raised or read** (audit-cp M-3045 LOW-A): `click --title ".*Terminal.*"` is refused without calling
    `focus_window` or capturing the frame, so a terminal is never brought to the front.
  - The bare `--x/--y` route's immediate re-check re-runs `root_refusal` on the second read as well as
    comparing hwnds (audit-cp M-3045 LOW-B), so a same-hwnd window that changed owner between the read and
    the press is refused rather than pressed.
  - Phrase **and** anchor boxes are filtered to those with EA's own splash root under them before the
    nearest pair is chosen (audit-cp LOW-3), so a terminal quoting the runbook beside the real dialog
    cannot shadow the real button with a nearer pair; a frame with no pair on EA's root refuses.
- **The outcome is the recapture, not the coordinates** (M-2953 M2). After the press the screen is read
  again; `clicked` is True only when the phrase no longer reads, so a press that changed nothing is
  retried (at most **6 attempts, 20 s apart**, never once a game window exists) instead of being
  recorded as a success. Each attempt and the receipt-level fields carry the root `hwnd`/`root_title`/
  `exe`/`pid`, `route`, `anchors`, `matched`, `box` and `anchor_px`, and a `skipped` sentence is
  cleared on the poll that presses — one receipt never says both. `--keep-splash` and `--dry-run`
  press nothing. The bound is `98a905d6`'s (restored by audit-cp MED-1): PC-2 measured the dialog
  taking about 40 s to draw, and an attempt is spent while the splash window exists but the phrase has
  not drawn yet, so 3 × 12 s gave up first.
- **A launch that stops still carries the receipt** (2026-11-30, `builder-109`, M-3086 gap 1). Both
  halves — `prelaunch` and `offline_continue` — are put on the `splash` block **before** the window
  wait, and the block is the live dict `progress["splash"]` points at, so a launch that stops inside
  `_wait_window` (no window, a manager stall) still says whether the offline press was skipped or
  lost. Before this, a stopped launch wrote only `splash.prelaunch`, because the offline half was
  merged after the wait that raised.

**Measured live, twice, 2026-11-19 (`splash-live-proof`; receipts `data/pilot_runs/2026-11-19_splash_cycle1/`,
`…_splash_cycle3/`, refusals `…_splash_cycle1_preflight_refused/` and `…_splash_cycle2/`).** With the app dead from a
previous dismissal, the hand-off **restarts EA Desktop itself** — `EALaunchHelper.exe` starts `EADesktop.exe`
(parent process name `ealaunchhelper.exe`, `IGO_EADesktop_<pid>.log` `STARTED:` at that second) — but **only if the
run gets to the start**: at the time a plain relaunch after a dismissal stopped in 4 s at the preflight's
`ea-client` row (*EA Desktop (EADesktop.exe) is not running*). **D38 settled that** (JR 2026-11-19): offline mode is
supported, an app this rule killed is expected, and the row now reports `warn` and lets the launch proceed — so a
loop needs no `--no-preflight` and no manual reopen (`builder-87`). Both launches killed the helper and the app on
sight and the game reached a usable main menu with the app dead (74 s and 31 s to `Madden27.exe`, 124 s and 76 s to
the menu; `MADDEN_FAILURES.md` §7). The two receipt caveats are fixed: a partial kill now keeps its dead PIDs and
names the stale ones, and `MAIN_MENU_RAIL` is in `MENU_SCREENS`, so a good launch reports `ok`. The direct route
needs no EA at all.

### 5.5 A Mod Manager that is alive but makes no progress (`--launch-stall`)

The other way a launch never gets a window is the opposite of §5.4: the manager does not exit, it
stays alive **waiting on a prompt of its own**. On 2026-11-17 (board `M-1838`) `Mu Test`'s launch
reached MMC's elevated symlink step, the elevation was never approved — Frosty logged *"The
operation was canceled by the user"* — and the manager then sat on a modal `Frosty Mod Manager`
dialog (410×175) with `ModData\Mu Test` an empty skeleton. Because WSL interop waits on the whole
process tree, the pilot spent **20 minutes** inside `cmd.exe /c start`: `_wait_window` never ran, so
`--launch-timeout 900` could not expire, and `--launch-grace` never applied because it only starts
counting once the manager has **exited**.

**The cap.** While `MMCModManager.exe` is alive, `jobs._wait_window` samples a progress signature
every poll (3 s) and resets a clock whenever it changes:

- the pack's own `ModData/<pack>` tree — file count (bounded to `STALL_SCAN_MAX` entries) and the
  newest mtime, the directories' own mtimes included, so creating a file counts before it is
  finished;
- the manager's own `run.bat`, `*.log` and `crashlog*` files in its folder, by count and newest mtime;
- the titles of the **game's** windows (`windows --title <game title>`), so a frame the launch would
  act on is one more change and then nothing changes at all. A window another program owns is not
  in this sample — see the next paragraph, which is where it is read.

`ModData` is `<game>\ModData` (`C:\Program Files\EA Games\Madden NFL 27\ModData`), overridden by
`MU_MODDATA_DIR` for a different install or a test. Nothing advancing for `--launch-stall` seconds
(default **240**, `LAUNCH_STALL`, at least 30) stops the wait as a **hand-back naming the prompt**
— approve MMC's elevation, or start MMC as administrator and apply the pack, then launch again —
with `launch_stall` (`seconds`, `files`, `windows`, `dependency_windows`, `next`) on the stop, so
`handback.json` records what was watched. `launch` reports the same reason as a stop.

**The stop says who owns the window it is waiting on** (`builder-104`, 2026-11-24; `MADDEN_FAILURES.md`
§6 item 3). The sample above is the game's windows, so a dialog belonging to a program the launch
depends on is invisible to it: on 2026-11-24 MMC sat on its own **`Update Profile SDK`** window
after a game patch and wrote nothing under `ModData`, and the stall named the elevated symlink step
while `launch_stall.windows` was `[]`. On the stop only — one read, through
`jobs.dependency_windows` and the driver's **unfiltered** `windows` list — the visible window
titles of `MMCModManager.exe`, `EADesktop.exe` and `EAAntiCheat.GameServiceLauncher.exe` are
collected. A titled one is named in the message as a person-needed hint (*"MMC Mod Manager has a
window open: 'Update Profile SDK' … a person is needed at the PC"*), the guess is downgraded to
what was actually seen (no applied-mod receipt was written, the pack tree's fingerprint never
moved, `applied` stays null), and the same text as before is kept when no such window is found or
the list cannot be read. The status stays `Stuck` in both cases, and **nothing is pressed on a
window outside Madden's**: the rule that the pilot acts on `Madden27.exe`'s own window alone is
unchanged, and answering the dialog (or approving the elevation) is JR's. The evidence rides the
stop's `launch_stall.dependency_windows` (`{process: [titles]}`, `null` when the list is unreadable,
never an empty answer for one), and a stalled `launch` receipt also records `applied: null` and
`applied_verified: false`, because a stall ends before any pack was proven applied.

**The boundaries** are the mirror of §5.4's:

- it **never fires while the manager is making progress** — a pack switch copies ~4.3 GB over
  ~6 minutes and advances the count and the newest mtime continuously, so the whole
  `--launch-timeout` is still available;
- it **never fires with nothing to watch** — no readable `ModData` tree, no manager file and no
  window means the probe returns None and the launch budget rules (a machine with the game elsewhere
  without `MU_MODDATA_DIR` is never cut short on a guess);
- it **never fires before the manager has been seen**, and it is off when the run started no manager
  (`--no-launch`, an already-running Madden);
- `--launch-stall` is validated like the other launch budgets: a whole number of seconds, at least
  `LAUNCH_STALL_MIN` (30), with `nan`/`inf`/`<= 0` refused before the saves folder, the manager or a
  key is touched.

**The direct route has nothing to watch here.** `--direct-exe` (§5.4) starts no Mod Manager at all,
so `--launch-grace` (which counts from a manager that has been seen and then exited) and
`--launch-stall` (which samples what a live manager writes) have no subject on that route. Both
flags are still accepted and validated, and both are recorded on `result.json` as `launch_caps`
with the window and menu budgets, so a direct receipt says which caps were in force; the window
wait simply runs on `--launch-timeout` alone, and the frame sample of `--load-stall` still applies
once the window is up.

**The cap has to be able to run at all** (audit A1 HIGH-1). It could not: `_start_madden` called the
launch runner **inline** before `_wait_window`, and on Seat 1 that runner was
`subprocess.run(cmd.exe /c start …)`, which WSL keeps inside until the whole descendant tree is gone.
With MMC blocked on its prompt the call sat for 20 minutes, so `--launch-stall`, `--launch-grace` and
`--launch-timeout` were all dead until it returned (measured: 1200 s, `launch_stall: None`). Two
changes, both kept: the Seat-1 start is **detached** (`Popen` with its own session and
stdin/stdout/stderr dropped, so interop returns as soon as the command is issued; a start that cannot
happen at all still fails inside `LAUNCH_SETTLE` and reads as the same refusal), and the runner is
called on a **daemon thread** so the window wait — and the caps in it — starts either way. An
injected runner that blocks is judged the same way; only a failure within `LAUNCH_SETTLE` (0.25 s)
is a refusal.

### 5.6 Before debugging a stop or a hand-back: the failure index

Every stop and hand-back in `data/pilot_runs` is already one of a few dozen **signatures**, and the
same ones recur, so **before you debug one, run the index**:
`.venv/bin/python3 -m tools.madden_failures --since <the day of your wave>` groups the corpus by
signature (kind plus the reason with window titles, seconds, counts, save names, pids and paths
masked to slots, so `after 600s` and `after 300s` are one row) and prints the count, first/last
seen, minutes burnt, the newest example run dir with its frame, and the curated row for it from
[`MADDEN_FAILURES.md`](MADDEN_FAILURES.md) — symptom, cause, fix, evidence and status; the
`launch-no-window` row is where §5.4's and §5.5's two causes are told apart. `--json` is the machine
form and `--check` exits non-zero when a signature has no guide row, so a new class is visible
instead of being repeated blindly: when that happens, add the class to `tools/madden_failures.py`
and a row to the guide (or hand it to the docs builder) and cite the index in your board NOTICE.
Its table's **`machine`** column groups a signature by the box that produced it (`pc1`, `pc2`, or
`pc1,pc2` for both; `-` for a record that predates the field), so the second PC's failures are
never read as this box's.

### 5.7 Before anything launches: the preflight, and a load that stops moving

Two failures used to cost a launch budget before anything named them: a machine that could not have
launched at all (`M-1843`, `M-1783`), and a game whose own load stopped moving after its window
appeared (`M-1865` Scope C, run `014233`'s 21 identical load-art looks).

**The preflight** (`jobs.machine_preflight`, M-1843 item 2) runs at the start of `launch`,
`boot-game`, `sim-season` and `advance`, **before the saves folder is touched, the manager started
or a key pressed**, and refuses a doomed run with one named cause. `--no-preflight` skips it; a dry
run always does. **Start-up park recovery runs before it** (audit A1 MED-1): a run that crashed
with `--park-saves` left the other saves in `Mu Saves Parked/<timestamp>/`, and the `saves` check
would refuse the very save `recover_park` was about to put back — `boot-game` and `launch` now
recover first, the order `sim-season` and `advance` already used. Its checks, in the order a doomed
run fails:

| Check | Reads | Refuses when |
|---|---|---|
| `game` | `Madden27.exe` (`tasklist`) | a drive job (`sim-season`, `advance`) is asked to press keys with no game running — it drives the game already on screen |
| `ea-client` | `EADesktop.exe` in the process list, its own visible window (`win.call(["windows"])`, title + not minimised) and the `criticalOffline` field in the newest of `EALaunchHelper.log` / `EALauncher.log` / `EADesktop.log` | it is running **with no window *and* `criticalOffline: true`** — the measured stuck state of 2026-11-16. **A missing client is not a refusal** (D38): the splash dismissal kills `EADesktop.exe`, so an absent app is expected and MMC's hand-off restarts it (measured 2026-11-19 21:02:01, M-2246) — the row reports `warn` and the launch proceeds |
| `ea-session` | EA Desktop's own **FSM state**: the newest `EADesktop*.log` written in the last 30 min, scanned newest first, the **last** `DesktopFSM[...]: state changed: X -> Y` over the whole file (a 400-line tail misses them). `has-auth:` is never read — every launch logs `has-auth:[false]`, signed in or not, and `has-auth:[true]` appears nowhere in JR's real logs (audit-c1 F1 on `4739eadd`, M-2051/M-2064). The state, the failing line and the file ride on the row | the state is `awaitingAuthentication` **and** a `"code":100105` line follows it — the client is on "Sign in to your EA Account" with a dead refresh token and refuses the hand-off — *open EA Desktop and sign in again (password/2FA), then launch again*. This is the state that passes `ea-client` and `ea-offline-mode` and still spent three 120 s launches on 2026-11-18 (M-2011). `authenticated` and `tempOffline` pass, and **no readable evidence is `unknown` and passes** — a missing, stale or state-free log is never a refusal |
| `ea-offline-mode` | EA Desktop's own **`"offline": true\|false`** field, last reading in the newest client log (`EADesktop*.log`, `IGO_EADesktop_<pid>.log`, only a log written in the last 30 min), else only the documented **`offlineMode`/`isOffline`** keys in its config under `AppData\Local\Electronic Arts\EA Desktop\` (a bare `offline` key is not this setting). The config is read **whether or not the `Logs` folder exists** — the expected `Logs` path is what names the Windows user, and dropping it lost real readings — and the answer's `file` names the file it came from (audit-codex P3) | **never** (D38, JR 2026-11-19): offline mode is a supported environment, and the splash it used to be blamed for is dismissed once `Madden27.exe` exists (the measured cause was an unanswered permissions dialog, M-2230). A positive reading is `warn` — reported, not refused; `false` is `ok`; no readable evidence is `unknown` |
| `ea-helper` | `EALaunchHelper.exe` and `Madden27.exe` in the process list (`tasklist`) | **never on its own** (D38; audit-10 F3): a leftover helper is reported as `warn`, and the launch's pre-launch clear ends it after every other refusal has passed (§5.4a). A helper the clear cannot end (an elevated one) is refused **there**, before the start, naming the manual `kill`. A helper **beside a running Madden** is a launch in progress: also `warn` |
| `mod-manager` | `MMCModManager.exe` (`tasklist`) | one is already open: `start` only focuses it, so the pack is never applied and two managers race `ModData` |
| `pack` | the requested pack in the manager's `manager_config.json`, plus that pack's `ModData` state | the manager does not hold the pack: `-launch <pack>` would apply nothing. The answer also says which pack is selected, whether this run writes `Mu Base` (`writes_base`) and what `ModData/<pack>` already holds |
| `saves` | the folder the run will use (`MADDEN_SAVES_DIR`, else the default) and the requested `--save` | the folder is missing or cannot be listed, or the requested save is not in it |
| `loaded-record` | `data/pilot_runs/.loaded_franchise.json` | the record is pinned to the **running** game (its `process` identity matches) and names a different tile than `--save`: that franchise is open and the load would be told the wrong one. An unpinned record is `stale` — recorded, never refused; the launch clears it anyway |

Every check's answer (`ok`, `warn`, `unknown`, `refused`, `skipped`) and what it read travel on
`result.json`'s **`preflight`**, so a healthy start is recorded as well as a refusal, and the ntfy
summary carries one line (`preflight ok (9 checks)`, `preflight refused at ea-client`). That
includes `boot-game`'s own hand-backs and its refusals after the preflight (`park`, `launch`, "a
franchise is already loaded"): they are returned by the job, not swallowed as a `PilotStop`, so the
block is passed to them explicitly (audit A1 LOW-2).

**The boundaries are the point**, and they are §5.4's: a check whose evidence cannot be read
answers `unknown` and never refuses. That covers a box that cannot run `tasklist`, a driver that
cannot list windows, a `manager_config.json` that cannot be found and — deliberately — **any test
process** (`jobs.machine_evidence()` is false under pytest, the same rule
`navigate._madden_identity` follows), so the preflight is proven against injected fakes and can
never read JR's desktop from a test.

**Why `criticalOffline` alone does not refuse.** §5.4's rule stands: on 2026-11-16 the launch
helper's own log carried `"criticalOffline":true` on a launch that **worked** as well as on the
ones that failed, and the stuck client was the one with no window. So neither reading alone is a
cause; the pair (no window **and** `criticalOffline`) is, and it is the state that actually spent
the ten minutes. A client with no window whose log does not say so is a recorded `warn`, not a
refusal — it may simply be starting.

**Why offline mode does not refuse (D38, JR 2026-11-19).** Offline mode is a **supported
environment**, not a misconfiguration: with the splash dismissed by the kill in §5.4a, an offline
client launches and plays normally (measured 2026-11-19: two launches, menus reached with the app
dead, `MADDEN_FAILURES.md` §7). The row therefore **reads** the state and reports it (`warn`), and
the launch proceeds; the old refusal is retired. The splash is not a symptom to wait out, and
offline mode was never the measured cause of the 2026-11-19 queue — an unanswered `This game
requires permissions` dialog was (M-2230). The signal is EA's own **`"offline"` telemetry field**,
which the client writes on every event: measured on this box on 2026-11-18, 90 `true` readings
through the offline session and `false` on every heartbeat after offline mode was turned off. Three
boundaries: **last reading wins**, so a client that came back online reads `false`; **only a log
written in the last 30 minutes counts**, so a `true` from a session that ended says nothing about
now; and **no evidence at all is `unknown`**. The helper's `rtp_shared_splash` gate and its
`Splash window started` line are deliberately **not** the signal — the same measurement shows both
on launches whose own event says `"offline":false`. `criticalOffline` is a different field and never
decides this row (the client on this box reads `criticalOffline:true` with `offline:false` while
working). The two sources carry their own keys and nothing else: `"offline"` in a log,
`offlineMode`/`isOffline` in a config — a generic `offline` flag in some config file is not this
state (audit-codex P3, M-1995) — and the last marker on a line follows the line's own text order
whichever shape it is written in. The config is read even when the `Logs` folder is absent, because
the expected log path is only what names the Windows user; losing it used to hide a real
`offlineMode: true` (the same finding).

**Why the EA session does refuse, and why it can never refuse a healthy client.** The client on
2026-11-18 passed `ea-client` (running, a main window) and `ea-offline-mode` (`"offline": false`) and
could not launch a single game: its refresh token was dead, so its FSM sat on
`awaitingAuthentication` and its token refresh failed with `"code":100105`, while
`EALaunchHelper.exe` waited out its 60 s watchdog and left no window (M-2011). Three launches,
120 s each, learned that. Four boundaries keep the row from crying wolf, and the first is the one
the row got wrong at first (`4739eadd`, audit-c1 F1, M-2051/M-2064): **`has-auth:` is not a
signal at all** — every external launch writes `has-auth:[false]`, signed in or not, and a
signed-in client's `Successful launch` follows 30 ms later, so any test on it refuses healthy
second launches and re-breaks itself on the next run; **only the state plus a later
`"code":100105` refuses**, so a client that signed in again (`-> authenticated`) passes and a
state line with no token failure behind it says nothing; **only a log written in the last 30
minutes counts**, and the dead-token client retries every 30 minutes, so its own stuck log is
fresh while it is stuck and a log from a finished session is not evidence; and **no readable
evidence is `unknown`** — a missing, unreadable, stale or state-free log passes with the note
that it could not be checked.

**Why the leftover helper is reported, then cleared (D38; audit-10 F3).** A helper still running with
**no Madden** is the measured aftermath of a hand-off that never completed (M-2011: two of them, in
three launches), and no preflight row looked for it before — `mod-manager` looks for
`MMCModManager.exe` only. It is no longer refused here: the launch's pre-launch clear ends it *after*
every other refusal has passed, with the pilot's own driver (`kill --name EALaunchHelper.exe`, on
`win_agent.KILL_ALLOW` for this). A helper the clear cannot end (an elevated one) is refused there,
before the start, naming the manual kill — that is the one case the operator must act on. A helper
**beside a running Madden** is a launch in progress, so that case is recorded as `warn` and the run
continues.

**The direct route skips all four EA rows.** `--direct-exe` (§5.4) starts the game itself, so a
client EA Desktop never touches cannot refuse it: `ea-client`, `ea-session`, `ea-offline-mode` and
`ea-helper` answer `skipped` with that note, while `game`, `mod-manager`, `pack`, `saves` and
`loaded-record` still run.

**The load stall** (`--load-stall`, default **120** s, at least 60; `jobs.wait_menu`). Once the
window is up, the menu wait samples the frame it is looking at on every poll: the screen name, the
`catalog["unknowns"]` signature and the OCR lines (`_frame_sample`). That is the discovery-side twin
of §5.5's file/mtime/window-title sample. A changed screen, signature or word resets the clock;
nothing changing for `--load-stall` is a load that is not progressing, and the wait stops naming the
screen and the signature — `load_stall` (`seconds`, `screen`, `signature`, OCR `lines`, `next`) on
the stop, so `boot-game`'s `handback.json` carries it and its `next` says to close the game (and EA
Desktop if it is windowless) and launch again. `launch` reports the same reason as a stop, with the
block on `result.json`. The frame **hash is not in the sample**: an animation keeps the pixels
moving while the load goes nowhere, and it would reset the clock forever. The launch budget keeps
its meaning — `--load-stall` can only *shorten* a wait whose frame has stopped changing, never a
load that is still moving, and the default is about five times the measured healthy load (~25 s).
The franchise load after a tile is confirmed keeps its own bounded waits (`LOAD_TIMEOUT`, 120 s),
so a hang there already hands back inside two minutes.

**A look that repeats is not OCR'd again (hash-first).** A full `Pilot.look` asks the driver for
`--ocr --hash --digest` and writes its PNG. Before it does, it asks one cheap question:
`look --digest --no-save` — no OCR, no PNG write across the WSL share. If the 160×90 digest equals
the previous frame's, **the picture is identical**, so the previous look's OCR and classification are
exactly what a fresh look would produce: the step reuses them, `frame.png` points at the earlier PNG
(moving it would destroy that step's own evidence), and the JSON carries `"repeat_of": <step>` and no
new PNG. If the digest differs, the full saved look runs — a hit costs one cheap call, a miss costs
one cheap and one full call. The frame is *reusable* only when all hold: the last look recorded a
digest; its screen is not in `GAME_STATE_SCREENS` (and it is not UNKNOWN with `last_known` there —
clocks and scorebugs always get fresh OCR); fewer than `OCR_REUSE_MAX = 3` looks in a row have reused
it; and the caller did not ask `look(fresh=True)`. `MU_PILOT_HASH_FIRST=0` turns the whole
thing off, and `navigate.HASH_FIRST` is the one line that flips the default (plan R1). A cheap look
the driver refuses is not an error: it falls through to the full look, because an optimisation must
never end a run. The cover probe, a forbidden-screen stop and `_CLEAR_LOADED_SCREENS` run on a reused
frame exactly as on a fresh one — they read the same classification of the same pixels. The one
place reuse is not trusted is the press that changes state: `confirm_on` takes `look(fresh=True)`
first when its frame is a repeat, because the border and rail are read from the PNG and a 3×3 +40
blob was missed once (audit-c1 L1).

**A wait that ends when the picture changes (`Pilot.idle`).** `idle(poll)` asks the driver for
`wait_change --digest <the last digest> --timeout <poll>` when the transport is the daemon or the
bridge, so a menu's settle time is one capture rather than a full look; without a digest, or on
`spawn`, it sleeps `poll` instead. It **never raises** — a driver error falls back to `sleep(poll)` —
and it deliberately does **not** adopt the changed digest: the next look must see the change and take
the full saved path, never reuse OCR that belongs to the picture before it. It replaces the fixed
sleep in `wait_for`, `_settle`, `goto`'s UNKNOWN branch and `jobs.wait_known`/`wait_menu`; `press`'s
`wait` stays a plain sleep, because a press needs its settle time even when the frame that follows it
changes.

**A daemon answers what happened to the call, and no lock spans processes.** One `COMMAND_LOCK`
serialises a daemon's commands, and a call waits for it only **inside its own timeout**. Three
answers, and a caller has to tell them apart (H1, audit-c1 M-2465):

- `200`/`422` — the command ran, and the body is the same dict the one-shot CLI prints.
- `504` — the command **started** and is still running past the body's `timeout`. It holds the lock
  and may already have pressed a key: never re-send it.
- `503` with `busy_not_run` — the lock stayed held for the caller's whole budget, so the command
  **never started**. Nothing was pressed, so a read may safely be retried.

A command that cannot take the lock in time is never queued to run later. Before that rule a `key`
already answered `504` ran whenever the wedged command let go, on whatever screen was up by then —
and under the spawn fallback that is a press out of order, or a double press after a retry above
re-sent it. **A `serve` that exits at once falls back at once** (audit-c1 L3): the default port is
derived from the checkout's path digest, so two checkouts collide 1 in 8; the loser's bind fails,
prints `port_in_use` and exits, and `win.call` stops waiting for it rather than spending
`DAEMON_START_S` on every call. **Nothing shares that lock across processes:** `COMMAND_LOCK`
belongs to one daemon, and neither the one-shot path `win.call` falls back to nor a daemon a second
checkout starts shares it. Only `CLAIM · Madden PC` keeps two checkouts (or a spike beside a job)
from driving the game at once; the exclusive bind (`SO_EXCLUSIVEADDRUSE`) stops a second daemon on
the **same port**, not a second driver on the machine.

**An unrecognised frame that never changes is frozen.** An UNKNOWN frame with **no** known-unknown
signature is tracked by `(digest, normalised lines)`. When both are unchanged for
`UNKNOWN_FROZEN_MIN_LOOKS = 3` looks **and** `UNKNOWN_FROZEN_S = 15` s, the frame is frozen: it will
not become a screen by waiting, so `look` asks for **one** Back when the last known screen carries
`unknown_back` and a recovery loop is running (`Pilot.recovering()`, entered only by `goto`,
`jobs.wait_known` and `jobs.wait_menu`), and otherwise stops `Unknown` with
`frozen unrecognised screen for Ns (no change in picture or text)`, `"frozen": true` and the three
`nearest_screens` in `stop.json`. Nothing is pressed outside those three loops **except the one Back
an entry's `back_on_timeout` spends when its own `max_s` runs out** (§3.1, `PRACTICE_TYPE`; JR
2026-11-30), one frozen frame never gets a second Back, and a frame the catalog *knows*
(`MADDEN_LOAD_ART`, `MENU_FRAGMENT`, …)
follows its `policy`/`max_s` instead (§3.1) — except inside `wait_menu`'s `--load-stall`, which keeps
its own timer and its own evidence. A frame whose picture or text changes keeps today's
20-look budget, and a frame with no digest is never called frozen — without pixel evidence the pilot
would be pressing Back on a screen it cannot see. 15 s is about five times the measured settle time
per hop, and the fallback with nothing pressed is what makes the rule safe (plan R3).

**A confirming Space clears Back until the next fresh look of a different screen (audit-c1 M1, tightened by audit-cp N1).** Every
`_confirm=True` press — `confirm_on`'s Space and `dismiss` — sets a flag that removes the frozen
frame's Back, and the flag is cleared only when a **fresh** look (`repeat_of is None`, never a
hash-first reuse) reads a **recognised screen other than the one the Space was pressed on**. The
reason is the operation a confirm starts: `jobs` confirms `ADVANCE_MENU` (and the save dialogs) and
then waits, and the advance or the save draws static, unrecognised frames. `last_known` is still the
menu the Space was pressed on, so before this rule one of those frames took a Back **into an
operation the game had already begun**; before U4 the same case stopped with no key. The
different-screen half matters because `confirm_on` waits 1.0 s and Madden often has not drawn the
transition by then: `wait_known`'s first look still reads the menu the Space was pressed on (with
hash-first, a byte-identical reuse of the very frame), and clearing the flag there handed the
advance's frozen frame exactly the Back the rule exists to prevent (audit-cp on `1a6517c2`). A
confirm that legitimately stays on its own screen therefore keeps Back off until the screen changes —
it stops instead of pressing, as it did before U4. The
`unknown_back` convenience is unchanged everywhere it was measured: a frozen frame after a screen
the pilot simply read still gets its one Back.

**A `patience` timeout is wall time, not looks (audit-c1 L2).** `jobs.patience` gives `Pilot` a time
budget (`unknown_budget_s`) counted from the first UNKNOWN frame of the run, so a load that keeps
animating hands back after its own `seconds` however many looks that took. The old conversion to a
look count spent a 60 s timeout in about 31 s, because `idle` returns as soon as the picture changes
and an animated frame therefore looks about twice as often as the poll implies. A recognised screen
restarts the budget, and a stand-in pilot without the attribute keeps the old look count.

### 5.8 A window over the game is not a load (`COVER_MIN_FRACTION`, the `cover` block)

`look` grabs **Madden's client rect** with mss, so it captures whatever is drawn on top of it. On
2026-11-17 that made four launches hand back `UNKNOWN [MADDEN_LOAD_ART]` (`--load-stall` at 120, 243,
182 and 90 s) while the truth was **`EALaunchHelper.exe`'s full-screen `EA Splash Screen` over the
game**, with EA Desktop's `EC:10007` "logged in on another device" notice drawn over it: OCR read
the splash's own MADDEN 27 promo art, which is exactly the words the load-art signature matches, and
behind it the game was at PRESS ANY BUTTON every time (`data/pilot_runs/tier-t-unblock-frames/`
`REPORT.md` FINDING 1, frames `01`→`03`, `09`; builder-46, M-1905).

**The rule** (`navigate.covering_window`, `Pilot.covered`): while a frame is read, Madden's client
window is compared with the other top-level windows — the same `win.call(["windows"])` list §5.7's
preflight uses, which is in **EnumWindows order, topmost first**, so a window listed *before* the
game is drawn over it. A visible, non-minimised foreign window (not another window of Madden's own
process) covering at least `COVER_MIN_FRACTION` (0.5) of the client area is a cover. A tooltip, a
notification or the taskbar strip never reaches it, and a window listed *behind* the game covers
nothing however much the rects overlap.

**A window that takes no input is not a cover** (audit A2 F3, M-1917). `win_agent._window_info` now
reports the window's extended style beside its style (`style`, `exstyle`), and a window whose style
carries `WS_DISABLED` (`0x08000000`) or whose extended style carries `WS_EX_TRANSPARENT`
(`0x00000020`) is skipped: it is drawn by the DWM but nothing can land in it, and the pixels under
it are still Madness's. That is NVIDIA's `NVIDIA GeForce Overlay DT` (`NVIDIA Overlay.exe`, measured
live: `style="0x9c000000"`, `exstyle="0x80020"` = layered + click-through, full-screen, above every
window, respawned within a second of being killed), which sat over the game and turned every changed
or UNKNOWN frame on that box into "a foreign window covers the game". The filter is the styles, never
an exe allow-list: `EA Splash Screen` and a real `Frosty Mod Manager` dialog carry neither flag and
are still named, and a driver that reports no style is treated as no claim.

**A covered frame is never believed.** It is saved as `steps/NNNN_COVERED.png`/`.json` (with the
discarded classification and the cover block beside it, so the evidence survives), it is **not**
classified as a screen, its picture is **not** read for a known-unknown signature (`stop()`
`read_signature=False`), and `last_known` is left alone. The stop names the covering window's own
title and exe, the share of the client area it covers, and what to do — close it (or wait for it),
and, when it is EA's launch helper showing an offline notice, dismiss that notice or close the helper
and check EA Desktop's connection. It arrives as the `cover` block (`title`, `exe`, `pid`,
`fraction`, `rect`, `game_rect`, `next`) on the stop, so `boot-game`'s `handback.json` and `launch`'s
`result.json` both carry it, with `next` from the block rather than "check the screenshot". A
**stepped** session (`step-start`/`step-do`/`--auto`) hands it back the same way (audit A2 F4):
`handback.json` carries the `cover` block and its guidance is the **first** entry of `next`, before
the generic `step-do … look`/`wait` commands, instead of being dropped with the stop.

**What it costs.** The probe runs on the two frames where a cover can arrive unseen — one that reads
UNKNOWN (the measured false hand-back) and one whose picture changed since the last look — so a
steady run of recognised looks still costs one driver call each. A stepped call has no in-process
screen, so its `last_known` from `step_state.json` stands in for "the picture did not change".
**The state that used to be blamed for this splash is `ea-offline-mode`** (§5.7), which is now
reported, not refused (D38): offline mode is supported, and the splash is dismissed by the kill in
§5.4a once the game exists, so no state check has to stand in for it.

### 5.9 A clone's sha256 is a guard (`--allow-changed-save`)

**JR's ruling, 2026-11-19 (M-2113 decision 7): a `CAREER-TUNE-*` clone's own sha256 is a guard.**
Every job that names one — `clone-save`'s destination, `sim-season`, `advance`, `watch-game`,
`boot-game`, and each call of a stepped session (`step-start`/`step-do`, which names the same clone
across several CLI calls) — reads the clone's sha256 **once, before it launches or presses
anything**, and puts it on the receipt as `save_sha256` (the sha the run found) and `save_sha`
(`path`, `sha256`, `previous`, `answer`, `allowed`, `recorded`, the registry's path, and
`last_run` — the job, run dir, time and status that left the clone — whenever a change was seen).
A run that may have written the named save hashes it once more when it ends and records what it
left: `save_sha256_after` when that differs from what it found, so the next run is an ordinary
one.

**The record is `data/pilot_runs/.save_shas.json`** (beside `.loaded_franchise.json`, and
`MU_PILOT_SAVE_SHAS` overrides it): one entry per clone with its sha256, the time, the job, the
run dir and the status of the last run that drove it (or of the sanctioned writer that wrote it).
A sibling `.save_shas.json.lock` is what one writer at a time holds while it reads, merges and
replaces the file. Under pytest the record is the run dir's own file (or a per-process temporary
file for a writer with no run dir), so no test reads or writes the live one.

**What it refuses.** A clone whose sha256 is not the one the last run left is **refused with both
hashes named** — `CAREER-TUNE-X changed since its last recorded run (left by … in …, status ok):
sha256 <previous> -> <now>` — because something other than a pilot run wrote it: another session on
the same clone, a hand copy, a killed Madden, a re-clone behind someone's back. The refusal happens
before the load, the park, the manager start or any key — and, on `sim-season`, `advance` and
`watch-game`, before the preflight too — so nothing is pressed and no launch is spent. (`boot-game`
runs its read-only preflight first, because the save's path under the park rules is only known
after it; the guard still lands before anything is parked, started or pressed.) The answer is `changed`; a clone with no record is `first` (and proceeds), an
unchanged one is `unchanged`. **`--allow-changed-save` is the debug escape:** the run proceeds and
the receipt records `allowed: true` with the previous run that left the changed clone
(`save_sha.last_run`). It always applies to the job route (`--auto` included) and to
`step-start`/`step-do`.

**Mu's own writers re-record the clone** (JR's ruling, 2026-11-19: D36 in `OPEN_DECISIONS.md`).
The league office and `facescan_build save` are sanctioned writers, not foreign ones, so after
their verified write each calls `jobs.record_save_sha` and the next job on that clone reads
`unchanged`:

- `pipeline/league_office.py` — `record_clone_sha` after the output's sha256 has been checked and
  committed at phase REPLACED (and in `--recover` when it finishes a replacement that happened).
  The receipt carries `save_sha256` and `save_sha_job`; a registry that cannot be read is
  `save_sha_error`, never a failure of a write that already happened.
- `tools/facescan_build.py save` — after its writer returns 0, the file it wrote is recorded under
  `facescan-save` (the output is a clone of its own, `<save>-FACES`, so its first record is right).

**A writer records only its own write** (audit-10 M-2214 N1). The league office passes the sha it
read from the clone before its write (`input_sha`, or the operation's `input_sha256` in
`--recover`), and `write_save_sha` compares it with the registry's record **inside the same lock**
as the write. When they agree the output is recorded, which is what makes `advance → league-office
replace → advance` `ok`/`unchanged` and means **no season loop ever passes
`--allow-changed-save`** (audit-c1 M-2160's F1 acceptance test). When they disagree — something
else wrote the clone first — **nothing is recorded**: the registry keeps the earlier record, the
receipt carries `save_sha_foreign_change` with the sha the writer expected and the one it found
(plus the same words in `save_sha_error`), and the next job still refuses that foreign change with
both hashes. `engines/tuning/season_loop.py` records nothing at all after an ingest: the league
office is the only writer inside one and records its own write, and a record made by the loop could
not tell that write from a foreign edit between the advance and the ingest — the no-write ingest
was exactly the case that blessed one.

Only the `CAREER-TUNE-*` class is recorded; a `CAREER-MU*` save is not guarded and has no record.

**A crash records `crashed`, not the pre-run sha** (M-2160 F2). The `job` wrapper and the stepped
verbs (`_step_verb`, `_step_job`) record what the clone holds in a `finally`-style handler for any
exception — a driver failure, `KeyboardInterrupt`, anything but a `PilotStop` — with
`status: crashed`, so a crash after the autosave copy does not make the next legitimate run look
like a foreign change. A crash still writes no `result.json`: the registry is the record.

**The AUTOSAVE→clone copy is atomic** (audit-10 M-2214 N2). Every place the pilot makes the named
save from Madden's autosave (`sim-season`, `advance`, `catch-up`, and the stepped
`step_advance._copy_autosave`) copies to `<save>.mu-tmp` in the saves folder and `os.replace`s it
into place (`jobs.replace_with_copy`), so a Ctrl-C or a killed process leaves the old save exactly
as it was instead of a truncated clone — which the `crashed` record would otherwise have blessed.
The sha a job records is always taken from the final file, after the rename; a `SIGKILL` can leave
the `.mu-tmp` file behind, and it is never the clone.

**A registry that cannot be read fails closed** (M-2160 F3). A file that exists but is truncated,
hand-edited or not a registry is a `jobs.SaveShasError`: the guard refuses and names the file
(`the clone-sha registry cannot be read (…): fix or remove that file, or point
MU_PILOT_SAVE_SHAS at another one`), and `write_save_sha` never replaces a file it could not read,
so every other clone's record stays byte for byte. A file that is simply **not there** is still an
ordinary first run. **One writer at a time** (F4): `write_save_sha` takes a `flock` on the sibling
`.save_shas.json.lock` around its read-merge-replace, so two runs cannot lose each other's entry.

**A spike passes the same guard** (F5). `spike-start` reads the brief's `CAREER-TUNE-*` clone
before it launches, loads or presses anything; a changed clone is refused with both hashes named
(there is no `--allow-changed-save` in a spike — clone a fresh one), and a start that goes ahead
puts `save_sha256`/`save_sha` on its result and records what it started on.

**What it is not.** The clone's `-AUTOSAVE` pair is **not** the guard: Madden rewrites it on every
advance, so it cannot tell one session's run from another's — the named save is the guard. The
managed `CAREER-MU*` class is not guarded either (it is driven in place under P7-00e's own rules,
not cloned). A save file that is not there records nothing and refuses nothing: the job's own
"no save … (clone-save first)" refusal already names it. And `clone-save` records the sha256 a fresh
copy actually wrote, so the first run against a new clone compares with its own copy.

## 5.10 The launch's own data path (`data_path_verified`), the landing signal, the start route, and the tuning void

`applied_verified` proves MMC wrote the pack's tree; it does not prove **the game is reading it**. On PC-2 MMC
starts `Madden27.exe -dataPath "ModData\<pack>"`; on PC-1 under MMC v1.1.0.7 + EA AntiCheat it starts a **plain
`"Madden27.exe"`** and names the pack in a file beside the exe instead. A game started any other way — EA
Desktop, a person, a stale hand-off — reads the vanilla data path while `ModData/<pack>` sits there fully
applied. Every `launch` receipt therefore carries these fields beside `applied` (audit M-2966; audit-cp M-2986;
live PC-1 reads M-3001/M-3036, audit-cp M-3037):

- **`data_path_expected`** — `ModData\<pack>`, the path the game must read;
- **`data_path_actual`** — what proved it: the `-dataPath` on the running game's command line, or the text of
  the consumed `<install>\datapath.old`, or `null` when neither answered;
- **`data_path_source`** — `"command_line"`, `"datapath_old"`, `"datapath_file"` (the unconsumed live file, always
  a `false`) or `"none"`, so a receipt says which answered;
- **`data_path_file`** / **`data_path_old_file`** — `read_datapath_file`'s reading of `<install>\datapath` and of
  `<install>\datapath.old`: each `path`, `present`, `text`, `mtime_ns` and `fresh` (whether its mtime is within
  2 s of, or after, this launch's start), or the same dict with `present: false` when it is missing.
  `read_datapath_files` returns both in one call; **`data_path_read_ns`** is when the launch took that read;
- **`data_path_verified`** — a tri-state:
  - **`true`** when the command line carries that path (case-insensitive, `/` and `\` alike, doubled separators
    and `.` segments folded, and an absolute path whose own segment-bounded tail is that argument — source
    `"command_line"`), **or** when the command line carries no `-dataPath` (or could not be read on a fresh
    launch) and the game **consumed** MMC's
    record: `<install>\datapath` is **absent**, and `<install>\datapath.old` is present, names the pack, was not
    written after the running process started, and is fresh for this launch (source `"datapath_old"`; freshness
    is not required when the applied tree's `basis` is `"mmc-reused"`, because that launch applied nothing and
    the record may predate it);
  - **`false`** when the command line was read and carries **another** pack's `-dataPath` — fail closed on a
    contradiction even when the records agree — or carries none and consumption is not proven: a still-present
    `datapath` (MMC wrote it; `dpapi.dll` never renamed it, so the game did not read it — M-3037's retracted
    vanilla shape), or no `datapath.old`, an unreadable/empty one, one naming another pack, one written after
    the running process started (M-3011 MED-1), or (with freshness required) one older than this launch;
  - **`null`** when neither the identity/command line nor a consumed record answers — EA's anti-cheat, a
    protected process, no identity, or the `Get-Process` fallback with no command line. **On a fresh
    launch the files are still read** (JR, 2026-11-29, M-3052/M-3055): an unreadable identity or
    command line falls through to the consumption check above, so a fresh launch with `datapath`
    absent and a fresh `datapath.old` naming the pack is `true`/`"datapath_old"` even with
    `process: null` (the shape of iter 0's receipt). The after-start bound still applies whenever
    `started` is readable, and a **readable** command line naming another pack still fails closed.
    `null` remains the answer for an `already-running` game or a `mmc-reused` tree with no readable
    identity: this run started nothing there, so no file can prove what that process read.

**Consumption, not the write (M-3037).** MMC writes `<install>\datapath`; `Madden27.exe`'s `dpapi.dll`
**renames it to `<install>\datapath.old`** as it reads it. So the proof taken after the game reaches a stable
screen is *`datapath` absent and `datapath.old` present, fresh and naming `ModData\<pack>`*. A fresh,
un-renamed `datapath` is the opposite of proof: on 2026-11-29 all four retracted supersim runs
(`d48-supersim-baseline`, `-v2`, `d48-supersim-tune` iter 1, `datapath_probe`) landed on the vanilla
`MAIN_MENU_RAIL` with a live `datapath` and **no** `datapath.old` (M-3036), while the one modded run
(`iter 0`, score 0.213) had `datapath.old` created and landed on `FRANCHISE_LANDING`. The pre-M-3037 rule
("a fresh `datapath` naming the pack") was therefore a false positive, and so was `64c08699`'s added
"datapath older than the process" clause; both are replaced by the consumption rule above. The records
persist after the game exits, so freshness still matters — a stale `datapath.old` from an earlier pack is
`false` — and the supersim loop's `clear_applied_tree` deletes both records before every MMC-route launch
(§5.10's tuning void; `M-3037` confirms that is what makes a fresh `.old` meaningful). A Windows rename
keeps the mtime, so a consumed `datapath.old` carries **MMC's write time** (after the launch start): do not
look for a rename-time stamp, and take the read **after the game reaches a stable screen** — `dpapi` renames
the record during the load — which is what `launch` does after `wait_menu` and what `data_path_read_ns`
records (audit-cp M-3048).

**Why the file at all (M-3001).** A single live launch on PC-1 read `command_line: "Madden27.exe"`,
`data_path: null`, parent `EAAntiCheat.GameServiceLauncher.exe`. The command line is readable for a
UAC-elevated Madden, so M-2970's elevation worry is answered; it simply has no `-dataPath`, which is why the
install's own records are read. The command line comes from `Win32_Process.CommandLine`
(`pipeline.gpu_queue.process_check` `madden_process_identity`): `Get-CimInstance Win32_Process` first,
`Get-Process` as the fallback for the pid/start identity only, and the Windows PowerShell found by
`_find_powershell_exe` so a WSL shell with no Windows `PATH` still finds it. The script travels as
**`-EncodedCommand`** (UTF-16LE base64), so its nested CIM filter quotes
(`-Filter ("Name='Madden27.exe'")`) are one opaque argument and WSL interop cannot strip them (M-2986 L5). The
`-dataPath` parser needs a separator after the flag (so `-dataPathOverride x` never matches) and takes an
unquoted value up to the next ` -flag`. `jobs.install_dir` resolves the install folder the same way the
applied-tree receipt resolves `ModData` (`install` argument, then `MU_MODDATA_DIR`'s parent, then the measured
path), and a process that may not judge the machine (pytest) reads nothing.

**The landing screen is the second signal (M-3037, M-3067).** Every launch also records `landing_screen` —
`"modded"` for `FRANCHISE_LANDING`, `FRANCHISE_LIST` or a hub, `"vanilla"` for `MAIN_MENU`/`MAIN_MENU_RAIL`,
else `"other"`/`null` — with `landing_screen_name` (the catalog screen itself) and `landing_franchise_mod`
(whether the config or applied tree enables a `Mu_FranchiseOnly*` mod: `true`/`false`/`null`), plus
`landing_note` when the launch fails this signal. **The landing's OCR words are not a vanilla discriminator.**
`AUTHENTIC`, `PERSONA ENGINE`, `ONLINE LEAGUES` and `TEAM PASS` sit on the real *modded* Franchise landing's
own header and tagline (M-3067 HIGH-1: 579 of 587 corpus landings carry them), so the catalog screen alone
decides; no vanilla frame classified as `FRANCHISE_LANDING` has been captured, and the consumed `datapath`
record is the real proof of what the game read. When the pack enables a `Mu_FranchiseOnly*` mod and the
launch (other than `--direct-exe`) lands on `MAIN_MENU`/`MAIN_MENU_RAIL`, the mod did not load into the UI,
so `applied.verified` is `false` with a reason naming the screen and the expected `FRANCHISE_LANDING`.
Without the mod the signal is recorded and fails nothing.

**The start route is on the receipt (M-3037).** `launch_start` is `"task:<name>"` when `MU_LAUNCH_TASK`'s
elevated scheduled task ran, `"cmd-start"` for `cmd /c start MMCModManager -launch`, `"seat-agent"` when the
Seat 2 bridge took the start, `"direct-exe"` for the direct route, and `"already-running"` when this run started
nothing (`null` on a launch refused before any start). M-3036 measured the scheduled task 7/7 modded against
`cmd-start` 4/5 vanilla, so the receipt and the tuning gate's void message name which one ran.

**What each answer does.** A `false` sets `applied.verified: false` with `applied.reason`/`applied.why`
quoting the expected path — so `applied_verified` can never be `true` for a vanilla run whose tree
merely still lists the pack. `null` fails nothing in the job itself: hidden provenance is unproven,
not negative, so a non-tuning launch keeps the applied tree's verdict. The **`--direct-exe`** route
(§5.4) starts the exe itself with no arguments and proves its pack with `direct_state` (`datapath`, then
`datapath.old`, and the tree — the staged records, read before the start), so it records `data_path_note`
saying why its `false` there is by design.

**The tuning void (JR, 2026-11-29; `M-2986` HIGH-1/HIGH-2, `M-2989`, `M-3037`, `M-3052`).** A supersim tuning
iteration is a season scored against a tuning mod, and it is void unless the launch receipt proves **both** that
the pack was applied and that the game read and showed it: `applied_verified is True`, on the MMC route
`data_path_verified is True` (the command-line source on PC-2, the consumed `datapath.old` on PC-1), **and**
`landing_screen == "modded"`. `false` (a vanilla or wrong-pack start), `null` (an unreadable CommandLine) and a
vanilla/other/unrecorded landing all void it: `engines.tuning.supersim_loop` writes a `log.jsonl` entry with
`score: null`, `scores: []`, `accepted: false`, `applied_ok: false`, `data_path_verified`, `data_path_actual`,
`launch_start`, `landing_screen`, `landing_screen_name` and `void`, calls no `sim-season`, and stops with a
`StepFailed`. The modded-landing requirement holds for **every** pack the loop launches, not only one with a
`Mu_FranchiseOnly*` mod (audit-cp M-3052 LOW-2): `launch` itself is narrower, but a tuning pack that lands
vanilla did not reach the UI. `launch` exits 0 even on an unverified apply, so the loop reads each repeat's own
`result.json` (`--run-dir <iter dir>/launch_<r>`), not the exit code; a missing or unreadable receipt is a void
too. Every void names the `launch_start` route — including the common `applied_verified: false` branch a
PC-1 cmd-start vanilla launch takes (audit-cp M-3052 LOW-1), which says `cmd-start` and points at
`MU_LAUNCH_TASK`'s 7/7 task. The `--direct-exe` route is exempt from the data-path check only: it is gated on
`applied_verified` and the landing signal, and records its `data_path_verified`/`data_path_actual` on the
scored entry too.

**The tuning launch route (JR, 2026-11-29, M-3052/M-3055).** `supersim_loop` starts every launch through
`MU_LAUNCH_TASK`, defaulting to `Mu Madden Research Launch` on a box that is not PC-2 (the route M-3036
measured 7/7 modded against `cmd-start` 4/5 vanilla). `--launch-task NAME` names another task, an inherited
`MU_LAUNCH_TASK` is honoured, `--no-launch-task` (or `--launch-task ""`) keeps the plain cmd-start route, and
PC-2 uses a task only when one is named. The standard `MU_LAUNCH_TASK` is managed (not retired, M-2430/M-2431).
The resolved name rides `config.json`, and every scored or void `log.jsonl` entry carries `launch_task` when a
task was used.

**Repeats are pinned to repeat 0's process (JR, 2026-11-29, M-3052/M-3055).** On the MMC route every repeat
`>= 1` must report `already_running: true` — the proof that `launch` reused the running game instead of
starting a new one — and, whenever both that repeat and repeat 0 carry a readable `process`, the same PID and
start time (`process_check.same_process_identity`, 2 s tolerance). A repeat that started a new game is a
mid-iteration crash/relaunch: the iteration is void, the void names the repeat and both PIDs (or the
`launch_start` route when `already_running` is false), no further season is simmed, and the run stops. An
unreadable `process` (PowerShell timing out) is unproven, not a second process: with `already_running: true`
it passes a repeat 0 that passed.

### 5.11 Seamless boot: pre-warming to pregame and the startup landing pointer (2026-12-18)

Design and PC rehearsal: [`SEAMLESS_BOOT_PREWARM.md`](SEAMLESS_BOOT_PREWARM.md). The pipeline
already knows the next game, so a prewarm arms on the game-preview key
`(team, season, week, save sha256, pack fingerprint, presentation mode)` after a quiet period
(or while Mu is hidden/absent) and runs the whole `boot-game --to pregame` path — pack, launch
(default MMC, `--direct-exe` kept opt-in with its applied-pack proof and receipt), splash-helper
dismissal, cold boot, save tile, hub verification, GAMEDAY → PLAY SEASON GAME → pregame card →
`GAME_PREGAME_READY` — then stops looking, parks at READY and writes `prewarm_ready.json`. The
Play click reveals that window (focus only; no launch, no key, no look) if the key still
matches; a stale/failed key never reveals the old screen and falls back to the synchronous
path. Measured on PC-1 with `Mu Base` on a fresh clone (`run 2026-12-18_0043_seamless_prewarm`):
**150.9 s** start → READY (launch/process seen 46.0 s, first frame +15.5 s, cold boot to landing
+19.8 s, landing/list/re-entry +27.2 s, tile load +16.1 s, hub verify/hop +16.2 s, GAMEDAY → card
+6.1 s, card → READY +4.0 s), click focus 10.7 ms with Mu foreground (0.0 ms already
foreground). **Focus steals interrupt on one desktop:** the driver refocuses Madden before every
`look`/`key`; with a simulated Mu window returning every 3 s every return was stolen back at the
next look (holds 0.28–4.15 s, median 0.92 s), and the launch itself moves foreground through
tasklist/MMC/EA helper windows too. So the design requires a distinct desktop/seat, or a
quiet/absence start plus a cooperative pause that never takes a look while Mu is foreground,
and restoring focus when parking. The finished-feature bar is in the doc: click reveal ≤ 250 ms
with zero keys/looks/launches, warm ≤ 180 s (≤ 420 s with pack apply), zero focus steals while
Mu is foreground, stale key never revealed.

Startup landing pointer: [`STARTUP_LANDING_POINTER.md`](STARTUP_LANDING_POINTER.md).
`<install>\datapath` (consumed to `datapath.old`) picks the applied `ModData` pack; the
last-save pointer is the first entry of the `RGGT` recent-franchise list in
`Documents\Madden NFL 27\saves\PROFILE-MADDEN` (FBCHUNKS + zlib Blaze TDF): its `RGNI` save name
and `RGST` pipe-delimited summary are what the `FRANCHISE_LANDING` LAST PLAYED/CONTINUE card
draws. Proven by editing those strings between launches (`ADVMEM`/`Jaguars` →
`PRWARM`/`Raiders`): landing OCR changed to `WEEK 3 VS RAIDERS` /
`CAREER-TUNE-PRWARM-AUTOSAVE`, and a read-only resident-memory scan at landing found the same
strings plus `PROFILE-MADDEN`/`datapath`/`ModData` in the process; the backup was restored
byte-for-byte. `RGOR` is only a derived index (swapping it did not change the card); there is
no fixed address — the signature is the `RGGT` list/strings in the profile.

## 6. Safety rules

- **Space** is only pressed through `confirm_on`, only on labels in the screen's `confirm_ok`, and, where the highlight can be read, only with the highlight on that label. **Arrows** are read from the selection where the frame shows one. A screen may declare `unreadable_selection: stop` (today only `GAME_PREGAME_READY`): there an unreadable selection is re-read once and then stops the run before the first arrow — the target's own box being readable is not enough — because a blind press lands the cursor on whatever row happens to be next (M-1000 finding 2 pressed 12 Downs onto a pregame hand-over's ADVANCED SETTINGS, one Space from the settings menu). Every other screen keeps the measured blind press, because some selected rows never OCR: `QUIT_CONFIRM`'s NO is absent from Windows OCR on most captured quit frames and one Down is the measured way onto YES (audit-cp M-1052, 2026-11-13).
- **Roster cards and decisions** are never selected (`never_select`): Project Mu makes roster decisions through the save writer.
- **Forbidden screens** (delete, and later online, store, sign-in) stop the run on sight. `forbidden_keys` (Q, E) are never pressed.
- **A stepped run re-checks everything on every call.** `step-start` and every `step-do` re-validate the save class, a running watcher, `never_select`, `forbidden_keys`, the quit-modal refusals and the `PLAY SEASON GAME` mode gate **before** the action, keep a stop lock that refuses further input, and turn a non-safety stop into `handback.json` instead of pressing on (§5.3). Stepping changes when a press happens, never what may be pressed: `--auto` loops the same primitives, it does not widen them.
- **Saves.** Only `CAREER-TUNE-*` saves are loaded, simmed or quit without JR, and never while `pipeline.watch_save` runs. A clone keeps the original's LeagueID, so the watcher would ingest it into the real franchise database. Two jobs drive a save outside that class, each only when told to: `catch-up` drives the real `CAREER-*` franchise, and only with the watcher running and under `CLAIM · Madden PC` (it refuses a watcher that isn't running, a TUNE clone, and a week that isn't CATCH_UP, and it allows exactly its own save's tile on CURRENT FRANCHISES for that run); **`sim-season --managed` (P7-00e, JR 2026-11-12)** accepts a `CAREER-MU*` managed save as an explicit second class, for the 2026–2033 CPU era's canonical `CAREER-MU2026`. The flag does not loosen the name rule — `CAREER-MU*` is refused without it, every other name is refused either way, and `CAREER-MUBASE` is refused even with it (hash-pinned, never simulated, P7-00a) — and it does not change the watcher rule (a managed run still needs `pipeline.watch_save` stopped; its weeks are ingested afterwards). It also lifts the TUNE-only quit guard for its own quit, because a managed save must quit to write its autosave and close the franchise for the league office; the lift applies only when the loaded franchise is the save's own tile (P7-00e F1). `clone-save`, `advance` and `watch-game` stay `CAREER-TUNE-*` only, and `clone-save` refuses a `CAREER-MU*` destination. **`boot-game` (P8-12)** takes `sim-season`'s two classes for the same reason and no other: it loads a save but never sims, quits or writes it, and it never starts a football play. **`boot-game --park-saves`** (§5.1) moves every other save into the sibling `Mu Saves Parked/<timestamp>/` for the run and moves it all back in a `finally`; **no other session starts a PC job while saves are parked** (the PC claim covers the machine), a killed run leaves them parked until `restore-saves`, and every saves-folder job (`launch` included) restores a leftover park at start-up. **`handback.json`** is the pilot's designed hand-back for `boot-game` (a timeout, an unrecognised screen, or a non-safety `Stuck` such as a bye week): it leaves Madden exactly as it is and tells JR what to press next, where a stop would otherwise leave him to work out where the run gave up; once the park is back it also carries the park's restore. A hub/save week or year mismatch or a `--franchise` that disagrees with the persisted confirmed tile in `data/pilot_runs/.loaded_franchise.json` is a safety stop (`stop.json`, exit 1), never a hand-back.
- **Asking first.** Every run asks JR before taking the PC, and says how long it takes. Quitting a non-TUNE franchise asks JR first.
- **Starting a game belongs to two jobs.** `watch-game` starts one and kicks it off; it never calls a play: every control between the kickoff and the half's last snap is a supersim one, and the half's last snap is the only football key press (JR, 2026-11-12). Its `--to supersim` route also kicks off, then holds on the super-sim screen so a static mod-check segment is positioned rather than timed. `boot-game` (P8-12) also opens a game but **makes no football call at all**: its last key is the pivot's SELECT (or READY for `--to kickoff`), it never kicks off or calls a play, and on a timeout or an unknown screen it hands control back to JR (`handback.json`) instead of pressing on. `HUB_GAMEDAY` stays `ADVANCE WEEK` only; PLAY SEASON GAME is a per-run policy allowance in both jobs.
- **Quitting a game** is `watch-game`'s own exit on a `TUNE-*` clone: it pins the pause menu's QUIT GAME, lifts it through the pilot's policy for that run, then confirms only `YES - EXIT TO MENU` in the measured `EXIT GAME` modal. `YES - EXIT TO DESKTOP` and `NO` are refused by the job even if a catalog lists them. No other job can reach QUIT GAME.
- **Never:** online play, purchases, deleting anything.

## 7. Extending the catalog

When a job stops as Unknown:

1. Open `stop.json` and view the screenshot it names (the Read tool shows PNGs). The `steps/NNNN_UNKNOWN.json` next to it holds the OCR lines and words.
2. Add the screen to `tools/madden_pilot/catalog.json`:
   - **Name and words:** an upper-case name; `all`, `any` and `none` taken from OCR **labels** (never numbers). Place it before any screen it shares words with, because the first match wins.
   - **`exits`:** `{TARGET: [[key, n] | ["highlight", LABEL] | ["confirm", LABEL]]}`. Every confirm label must be in `confirm_ok` (the nav tests check this).
   - **`confirm_ok`:** only labels that are safe to accept. A decision gets `[]` with `forbidden_confirm` or `never_select`.
   - **Highlight:** `options`, `default`, `nav` (vertical or horizontal) and `highlight` (`border` or `ocr_order`; both now read the row **inside the selected region** from the image, and a lone bright line is not evidence). `aliases: {LABEL: [other real readings of the same row]}` restores a measured truncated label. `line_is: [PHRASE]` requires a whole OCR line, for a word that also appears inside a ticker.
   - **Flags:**
     - `repeat`: a multi-page screen that looks the same page to page;
     - `wait_or_back`: a video;
     - `forbidden` or `forbidden_keys`;
     - `no_route`: never a target;
     - `todo`: a guess.
   - **`note`:** where it was seen (run dir and step).
3. Add a row to §3 here, and a route to §4 if it adds one.
4. Run `pytest -m "not integration" tests/test_madden_pilot_nav.py tests/test_madden_pilot_jobs.py`, then `--dry-run` the job again.
5. Retry the job, asking JR again for the PC.

Next screens to catalogue:
- `MAIN_MENU` Franchise selection observed during G0 (2026-11-01); catalog now permits only Franchise confirmation. Other main-menu modes remain uncatalogued. A one-mode menu pack (Mu Franchise Only) has no `MAIN_MENU` at all: its main menu reads as `FRANCHISE_LANDING` (2026-11-11);
- the loading frame between `FRANCHISE_LANDING` CREATE / LOAD and `FRANCHISE_LIST` (reads as UNKNOWN for a second or two);
- what Tab (savepoint) shows;
- the preseason/cutdown stops (PreSeason week 0 and week 3+) and whether the cutdown has its own advance;
- a pre-snap screen for `first_down_line`;
- the settings screens for `set-setting`.

G0 presentation research uses a separate local g0/research_catalog.json permitting Play Season Game only after loaded CAREER-TUNE-* identity is verified. The normal pilot catalog retains its Advance Week-only guard. JR confirmed TUNE-PRESENTATION-G0 during the live run. This does not authorize playing production franchises.

## 8. Spikes

For a screen you need explored that the catalog doesn't know, request a spike rather than widening the pilot: one fresh session runs one written brief under a code guard (`tools/madden_pilot/spike.py`) — `spike-start`, `spike-look`, `spike-key`, `spike-confirm`, `spike-goto`, `spike-record`, `spike-check`, `spike-end` and the after-run `spike-analyze` — captures frames and clips, runs fixed asset checks, and posts a report for the requester to catalogue. The guard is above the pilot, not in the agent's judgement: caps, hard-stop words, key and confirm allow-lists, TUNE-only saves, and the clone's own sha256 guard (§5.9: a changed clone is refused with both hashes named, and a start that goes ahead records what it started on). The brief format, the report format, the guard rules, the vision backends, the asset-check specs and a worked example are in [`MADDEN_SPIKE_AGENT.md`](MADDEN_SPIKE_AGENT.md); the skill is `/madden-spike <brief.json>`. The rules above still hold inside a spike: no roster cards, no online, no purchases, no deletes, and JR's yes before the PC.

## 9. Aster Multiseat (Virtual Desktop Default & Multi-Seat Spawning)

By default, `tools/madden_pilot` targets **Seat 2 (the virtual desktop)** rather than Seat 1 (JR's primary monitor), so automated launches, captures, and inputs never block or steal focus from the primary desktop.

**Standing rule — Seat 2 is tabled (JR, board `M-1781`, 2026-11-16).** Until JR un-tables it, **all PC
work runs in Seat 1** and every pilot run sets `MU_PILOT_LOCAL=1` and
`MADDEN_SAVES_DIR=/mnt/c/Users/jrere/Documents/Madden NFL 27/saves` (the probe in item 3 is not used,
so a live bridge cannot route the run to Seat 2 behind the caller's back), claims
**`CLAIM · Madden PC (Seat 1)`** — `CLAIM · Madden PC (Seat 2)` is not available — and takes JR's
desktop for its duration: keep the run short, let only the pilot's own presses reach the Madden
window, and leave the desktop clean. Seat 2 also needs `MuAgent` signed back in (it was logged out at
the 2026-11-16 13:14 reboot), and a modded launch there cannot start Madden at all while that session
has no EA app (`M-1778`).

### 9.1 Default routing and overrides

`tools/madden_pilot/win.py` (`seat_url()`) resolves the target seat in this order:
1. **`MU_PILOT_LOCAL=1`** (or `MU_PILOT_SEAT_URL=local|none|0|false`): forces **Seat 1** (primary desktop, spawns `win_agent.py` directly from WSL).
2. **`MU_PILOT_SEAT_URL=http://127.0.0.1:<port>`**: routes every `win.call(...)` and `jobs._default_launch_runner(...)` (`MMCModManager.exe -launch <pack>`) to that specific seat bridge.
3. **Default (unset, outside `pytest`):** probes `GET http://127.0.0.1:17420/health` (`0.25 s` timeout). When Seat 2's bridge responds `{"ok": true}`, all pilot commands automatically run inside **Seat 2 (`MuAgent`)** on the virtual monitor (`VDD by MTT`). If Seat 2's bridge is not running, it falls back to Seat 1.

Verify which seat is active before a run:

```bash
curl -s http://127.0.0.1:17420/health
# {"ok": true, "user": "MuAgent", "session_id": 4, ...}
```

### 9.2 How Seat 2 is set up (`MuAgent`)

- **Virtual Display & ASTER Workplace 2:** Virtual Display Driver (`C:\VirtualDisplayDriver\`, `VDD by MTT`, `<count>1</count>`) is assigned to ASTER Workplace 2 with auto-login user `MuAgent` and no physical keyboard/mouse. Seat 1 (`jrere`) keeps the physical `DELL P2723DE` and physical input devices.
- **Seat 2 Pilot Bridge:** `tools/madden_pilot/seat2_bridge.py` runs inside `MuAgent`'s interactive session on `127.0.0.1:17420` (auto-started at `MuAgent` logon by the `MuPilotSeat2Bridge` scheduled task registered via `C:\Madden27Modding\MuPilot\start_seat2_bridge.ps1`). **It imports `win_agent.py`, so `win_agent.py` must sit beside `seat2_bridge.py` in `C:\Madden27Modding\MuPilot\`** — the pair moves together, and a bridge without its agent refuses to start. The bridge's own state file (its port and `X-Mu-Token`) is written to **`C:\Madden27Modding\MuPilot\state\agent-<session_id>-<digest>.json`** (the digest is the first 8 hex of `win_agent.py`'s own normalised path, so two checkouts get one bridge state file each): Seat 2 runs as `MuAgent`, and the WSL user cannot read that account's `%LOCALAPPDATA%` (spike S-B), so the token's home is that world-readable folder instead. `MU_SEAT2_STATE` overrides the file, `MU_SEAT2_PORT` the port.
- **Live Audit Viewer (TightVNC Loopback):** `C:\Madden27Modding\MuPilot\seat2_vnc.ps1` (run in an Administrator PowerShell) stops the default Session-1 `tvnserver` service and attaches `tvnserver.exe -run` to Seat 2's desktop on `127.0.0.1:5902`. Open `C:\Program Files\TightVNC\tvnviewer.exe` → `127.0.0.1:5902` on Seat 1 to inspect Seat 2 live.
- **Modded Launch Permissions & Saves:**
  - `MuAgent` has `icacls` Modify (`M`) permissions on `C:\Program Files\EA Games\Madden NFL 27` and `ModData` so `MMCModManager.exe` and `Madden27.exe` run **non-elevated** inside Seat 2 (required by `win_agent.py`).
  - `C:\Users\MuAgent\AppData\Local\MMC\manager_config.json` holds the pack definitions.
  - `MuAgent`'s saves live in `C:\Users\MuAgent\Documents\Madden NFL 27\saves\` (isolated from `jrere`'s saves — copy `CAREER-TUNE-*` saves there before running `sim-season` or `boot-game` in Seat 2).

### 9.3 Spawning another Madden session on a virtual desktop (multi-path testing)

To run an additional isolated Madden session on its own virtual monitor (for example, Seat 3 alongside Seat 2, or Seat 2 alongside Seat 1):

1. **Add a virtual monitor:** Set `<count>2</count>` in `C:\VirtualDisplayDriver\vdd_settings.xml` (and restart the VDD driver / reboot if needed) so Windows exposes a second `VDD by MTT` display.
2. **Create an ASTER workplace & local user:** Create a local Windows account (e.g., `MuAgent2`), grant it `icacls` Modify on `Madden NFL 27` / `ModData`, copy `manager_config.json` to `C:\Users\MuAgent2\AppData\Local\MMC\`, and assign the new `VDD by MTT` display + auto-login `MuAgent2` to ASTER Workplace 3.
3. **Start a seat bridge on a distinct port:** Inside that workplace's interactive session, start `seat2_bridge.py` with `MU_SEAT2_PORT=17421` (and optionally a TightVNC instance on a separate loopback port for viewing).
4. **Target that seat from an agent:**
   ```bash
   MU_PILOT_SEAT_URL=http://127.0.0.1:17421 .venv/bin/python -m tools.madden_pilot launch --pack "Mu Tune"
   ```
   Each agent sets its own `MU_PILOT_SEAT_URL` so their `look`, `key`, `record`, and `boot-game` calls stay isolated to their assigned seat.

**Concurrency caveats on one PC:**
- **Board coordination:** `CLAIM · Madden PC` still governs shared host resources. Two agents may only run concurrently when they do not race on the same `Madden NFL 27` install or `ModData`/`datapath` file.
- **Shared `datapath` & EA Desktop:** `MMCModManager.exe -launch <pack>` writes `C:\Program Files\EA Games\Madden NFL 27\datapath` and shares `ModData`, and EA Desktop normally permits one active session per EA account. Simultaneous modded sessions on one host require separate game installs / EA accounts (or running one session on Seat 2 while Seat 1 stays free for desktop work).

