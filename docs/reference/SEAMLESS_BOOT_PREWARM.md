# Seamless boot: pre-warming the next game so the click reveals an already-loaded pregame

Status: DESIGN + PC REHEARSAL + STARTUP POINTER SEARCH, 2026-12-18, session `seamless-boot`
(deepseek-v4.1-flash). Desk half first; PC work on `pc:pc1` only after the live lease was free.

Related: [`MADDEN_PILOT.md`](MADDEN_PILOT.md) §5.4 (`--direct-exe`), §5.4a (the EA splash
dismissal), §5.10 (`data_path_verified` and the landing), §5.1 (`--park-saves`), and
[`STARTUP_LANDING_POINTER.md`](STARTUP_LANDING_POINTER.md) (the landing/startup pointer search).

## 0. The bar

`boot-game --to pregame` already does the whole path — launch, cold boot, save tile, GAMEDAY,
PLAY SEASON GAME, pregame card, stop on the `GAME_PREGAME_READY` (READY) screen — and `--to
kickoff` goes further. Making the path exist is not the problem; making the **wait invisible** is.

Automatic is not the bar. A menu walk JR has to sit and watch costs the same as walking the menus
himself. The finished feature is: **the pipeline knows the next game, starts the load before JR
clicks Play, and the click reveals an already-loaded pregame** — no launch wait, no menu, no keys
after the click. The click is a reveal, not a start.

Focus-free menu driving (the gated ladder and its PC verdict): see [`FOCUS_FREE_MENU_DRIVING_BRIEF.md`](FOCUS_FREE_MENU_DRIVING_BRIEF.md) — Gate 0 fails (Madden auto-pauses on focus loss), `PostMessage` fails on title/landing/list/hub, WGC reads occluded but not minimised.

## 1. Design

### 1.1 What the pipeline already knows (the prewarm key)

Before the click the server side already has every input the boot needs:

- the user's team, the next game (`season`, `week`, `home`/`away`) and the loaded save
  (`pipeline.mod_packs.current_week`/`load_games`, `server.franchise_api.next_game`, the same
  inputs `pipeline.game_launch.launch` uses today);
- whether the team has PENDING `franchise_pending_moves` (a prewarm refuses while any are pending,
  exactly as `launch` does);
- the presentation mode/config and the pack name (`presentation.active_mode`/`load_config`,
  `mod_packs.choose`), and the pack fingerprint (`mod_packs.pack_fingerprint` / the applied
  `mods.json` receipt);
- the save's own sha256 and header (`jobs._save_header`, clone-sha registry when it is a clone);
- the machine state: no `pipeline.watch_save`, no `MMCModManager.exe`, no conflicting pilot job.

That tuple `(team, season, week, save, save_sha256, pack, pack_fingerprint, presentation_mode)`
is the **prewarm key**. A prewarm is only valid for its key: if any part changes before the click
(save edited, week advanced, pending move added, pack changed, a different game becomes next) the
prewarm is stale and must not be revealed — it is discarded and the click falls back to the normal
path.

### 1.2 Trigger: when the load starts before the click

Two triggers, both server-side and keyed on the prewarm key:

1. **Game-preview arm (quiet period).** When the franchise page / game preview for the next game
   is open and the next game is known, the server arms a prewarm after a quiet period
   (`PREWARM_QUIET_S`, proposed 5 s of no pointer/keyboard input in Mu, and not while an input is
   focused in a text field). The first stage — resolving the game, building/selecting the pack —
   can run immediately (it takes no focus and no window); the second stage — starting Madden and
   driving it — fires only when the quiet period passes on the same key.
2. **Absence trigger (the "not looking" case).** When Mu is hidden/minimised or loses window
   focus for `PREWARM_ABSENT_S` (proposed 10 s) with the game preview still open, the quiet period
   is considered satisfied and the prewarm runs while JR is away. This is the intended seamless
   case: JR clicks Play after switching back and the game is already waiting.
3. **Explicit Prepare (optional, always allowed).** A "Prepare game" control starts the prewarm
   immediately; it is also the escape hatch for a user who wants to opt in without waiting for a
   quiet period.

If a prewarm is already in flight for the same key, arming returns its progress instead of
starting a second one. If the key changed, the old prewarm is cancelled/marked stale before a new
one is armed. Only one prewarm job may exist at a time (it is a normal pilot job and takes the
same single-PC lock/claim rules as `boot-game`; it must not race `pipeline.watch_save`, another
agent's `pc:pc1` job, or `MMCModManager.exe`).

The `POST /api/franchise/{abbr}/game/prewarm` result carries the state
(`idle|arming|launching|loading|pregame_ready|stale|failed`), the prewarm key, and timings; the
existing `POST /api/franchise/{abbr}/game/launch` becomes **reveal-if-ready, else launch** so no
caller has to change.

### 1.3 Before the click (all of it happens unobserved)

The prewarm runs the existing `boot-game` path to `--to pregame` (on the real save class, a
managed `CAREER-MU*` save is allowed only with `--managed`, never `CAREER-MUBASE`; on a rehearsal
clone it is `CAREER-TUNE-*`):

1. **Key + pack.** Validate the prewarm key, refuse pending moves / watcher / open manager.
   Build and select the game's pack (`mod_packs.build_pack` → `write_pack`) and, if a pack switch
   is needed, let MMC stage it. This is the only unbounded leg (a ~4.3 GB `ModData` copy was
   measured at ~6 min in `MADDEN_PILOT.md` §5.4); doing it here is the point of a prewarm.
2. **Launch — both routes kept.**
   - Default/opt-in **`--direct-exe PATH`**: the direct route is kept in the design. It starts
     `Madden27.exe` itself after proving the applied pack (manager config membership, a nonempty
     `<install>\ModData\<pack>`, and `datapath`/`datapath.old` naming that pack), with no
     `EALauncher`/RTP hand-off. It is still opt-in: measured 2026-12-17 18:39:47, a direct-exe
     start saw `Madden27.exe` at +9 s but no game window in 300 s after the splash helper was
     killed (`2026-12-17_183947_launch`, `status: stopped`). Until that is understood, the
     prewarm's default stays the MMC `-launch` route and `--direct-exe` is the route the design
     preserves for the box/config where it wins; both routes carry the same receipt
     (`launch_route`, `launch_caps`, `launch_start`) and the same prewarm key.
   - MMC route: `cmd.exe /c start "" "<MMCModManager.exe>" -launch "<pack>"` (or the proven
     scheduled task when configured), with the manager/window caps (`--launch-timeout`,
     `--launch-grace`, `--launch-stall`, `--load-stall`).
3. **Splash kill.** Keep the existing splash dismissal in the design: the pre-launch clear of a
   stale past-watchdog helper, and the `_SplashWatch` that, on the first window-wait poll that
   sees `Madden27.exe`, kills the EA splash holders so the shared-RTP splash never holds the
   launch. For this feature's discipline **the splash kill must not kill `EADesktop.exe`**:
   kill `EALaunchHelper.exe` / `EALauncher.exe` only and record `EADesktop.exe` as left alone.
   (The shipped `_SplashWatch` currently kills `EADesktop.exe` on JR's 2026-11-19 ruling; a
   prewarm must not inherit that kill under the "never kill EADesktop" rule. This is a named
   implementation change, not a removal of the splash kill.)
4. **Cold boot to a menu**: splash/title/ACCOUNT ERROR dismissed, landing on the franchise page
   (`FRANCHISE_LANDING` on the one-mode Mu pack).
5. **Load the save's own tile**: CURRENT FRANCHISES → the save's tile → Proceed through
   `PROGRESSION_WARNING` if it appears → wait for the hub. `--park-saves`/the sole-tile load is
   allowed only for a test fixture where parking is safe; it is **not** used on the user's real
   saves folder (it moves production saves while parked).
6. **Verify the loaded save and game week** exactly as `boot-game` does today (`_verify_loaded`,
   hub header vs the save's own header, regular-season game week); any mismatch stops the
   prewarm as a safety stop, never a reveal.
7. **Open the game**: GAMEDAY → PLAY SEASON GAME (the per-run policy allowance, still never on a
   plain `HUB_GAMEDAY` walk) → pregame card (PIVOT or PRIMETIME reading, same unlabelled SELECT)
   → `GAME_PREGAME_READY` (READY). Stop there. **No READY confirm, no kickoff, no football key.**
8. **Park at READY and stop looking.** The prewarm process writes `prewarm_ready.json` with the
   key, save sha256, pack fingerprint, PID/process identity, screen `GAME_PREGAME_READY`, year,
   week, route, splash receipt and timings, then **stops the driver loop** — no more looks, so no
   more refocuses. The game sits at READY (it accepts the READY prompt whenever JR arrives).
   The prewarm state becomes `pregame_ready`.
   - It holds a TTL (proposed 15 min). On expiry the state becomes `stale`/`idle`; the game is
     not quit from READY (the pregame card has no safe quit route — a Back on the card is the
     press measured to sim a week in memory, M-1801). A later click with the same key re-validates
     with one look or accepts the recorded state if the process identity still matches; a click
     with a new key starts fresh after closing the old game cleanly (or leaves it to the operator).

`--to kickoff` is **not** part of the invisible prewarm: after READY the unattended broadcast
intro is ~61 s (measured 2026-11-13; READY→kickoff live ~87 s on 2026-11-14). It may be offered as
a post-click option (click Play → confirm READY → intro plays while the user settles), but the
named feature stops at every pregame visible.

### 1.4 After the click (nothing to wait for)

`POST /game/launch` with the prewarm key:

- **`pregame_ready` and key matches** (save sha unchanged, next game unchanged, pack fingerprint
  unchanged, PID alive and same process identity): do **no launch, no key, no OCR**; restore and
  foreground Madden's window (one explicit focus action, sanctioned because JR just clicked Play),
  optionally leave Mu on top/minimised as the UI chooses, and return
  `{prewarmed: true, revealed: "GAME_PREGAME_READY", click_to_visible_ms, ...}`. JR is looking at
  the pregame screen.
- **Still in flight (`arming/launching/loading`)**: return progress and let the UI wait on the
  same job (or stream progress); the click is still a reveal when it reaches READY. If the user
  cannot wait, the click can continue the same job (not start a second game).
- **Stale / failed / expired**: do not reveal a wrong game. Discard the prewarm and fall back to
  the current synchronous launch/boot path (or report the failure if it was a safety stop).
  A stale prewarm whose save sha changed is never accepted.
- **No prewarm**: unchanged current `game_launch.launch` behaviour.

The existing presser-decline side effect of a real Play Game must run on the click (not on the
prewarm): a prewarm is not a launch in the press-room sense, so arming/prewarming must not
decline JR's unstarted presser or start the beat wakeup. Only the reveal/click does that.

### 1.5 Focus: the hard constraint and what to do about it

**What the driver does today.** Every `look` and every `key` in `win_agent.py` calls
`ensure_foreground("Madden NFL 27")`: if Madden is not the foreground window it restores it and
takes the foreground with an Alt tap + `AttachThreadInput` + `SetForegroundWindow` (up to 3
tries), and refuses to proceed otherwise. Madden minimises whenever it loses focus. So on the same
Windows desktop, while a prewarm is running, **each look — roughly every 1.5–2.5 s (CPU OCR is
1–2.4 s of each look in the 2026-12-17 runs) for the whole 1–3 min of the boot — yanks the
foreground back to Madden**. If JR is reading in Mu (or any browser), his window is pushed behind
and typing/reading is interrupted every couple of seconds; at the end the game is left in front.
That is not tolerable for an automatic background prewarm on JR's desktop.

**What holds up, in order:**

1. **A distinct focus window (recommended).** Run the prewarm on a separate Windows desktop / a
   second seat (the pilot already has the Seat 2 bridge, `MU_PILOT_SEAT_URL` /
   `seat2_bridge.py`, and `MADDEN_PILOT.md` §9 documents Aster multiseat virtual desktops). The
   driver's `SetForegroundWindow` only moves focus inside that seat/desktop; JR's Mu desktop is
   untouched, zero steals while he reads. The click switches to that desktop and focuses the
   already-running Madden window (or the window is moved to JR's desktop on reveal). This is the
   only mitigation that fully removes the steal on the same machine.
2. **Quiet period + absence trigger + cooperative pause (same desktop fallback).** On one
   desktop, do not start driving Madden while Mu is foreground/visible: require
   `PREWARM_QUIET_S` of no input and either Mu hidden/unfocused (`PREWARM_ABSENT_S`) or the
   explicit Prepare action. Add a **pause flag** the driver checks before each look/key: while
   Mu is foreground (or the user is active), the prewarm does not take a look, so it cannot
   steal focus back; it resumes when Mu is hidden/unfocused again, and a click on Play explicitly
   lifts the pause (the click is the user granting focus). Worst case when JR returns at the
   instant of a look is one steal; after that the prewarm is paused, not a stream of steals.
   The prewarm should also restore focus to the window that had it before the prewarm began when
   it parks at READY, so the finished prewarm leaves JR where he was until he clicks.
3. **Delayed start / explicit opt-in.** If neither of the above is available, gate the prewarm
   behind the Prepare action or a visible "preparing in N s" banner so the focus reservation is
   consented to; never start a same-desktop focus-taking walk silently while the user is active.

### 1.6 Timings already measured for each leg

From `data/pilot_runs/` receipts (CPU OCR backend; each look is a capture + OCR + classify of
about 1.5–2.5 s):

| Leg | Measured | Source |
|---|---|---|
| Pack build / apply / switch | 0 s when the pack is already applied; a ~4.3 GB `ModData` copy is documented at **~6 min**; one Dec-17 launch with a fresh apply took **185 s** from start to first look | `MADDEN_PILOT.md` §5.4 (`--launch-timeout` note); `2026-11-21_060934_boot-game` (4.58 min total) |
| MMC start → `Madden27.exe` seen (splash kill same second) | median **40.5 s** (n=12 launches Dec 8–17; min 23 s, max 162 s) | `result.json` `started` → `splash.game_seen_at`; `data/pilot_runs/*_launch` |
| MMC start → first menu (`FRANCHISE_LANDING`) | median **73.5 s** (n=13; min 62.7 s, max 197.1 s; includes the leg above and the cold boot) | `started` → first `steps/` frame landing |
| Splash dismissal | **0 s added** — the kill happens on the same poll that first sees `Madden27.exe` (e.g. 18:45:52 seen and dismissed; 18:39:57 direct) | `result.json` `splash.game_seen_at`/`dismissed_at` |
| Cold boot splash → ACCOUNT ERROR → landing | **~7–9 s** (BOOT_SPLASH→ACCOUNT_ERROR 3.6–5.6 s; ACCOUNT_ERROR→FRANCHISE_LANDING 3.3–5.7 s) | `2026-11-16_161242`, `2026-11-21_060609`, `2026-11-21_060934`, `2026-12-17_184519` step `t`/mtimes |
| Tile load: landing/list → hub (`PROGRESSION_WARNING` → load) | **~14–31 s** (the catalog's measured "about 25 s"; e.g. list 06:06:41→hub 06:06:57 = 16 s; list 06:13:15→hub 06:13:46 = 31 s incl. walk; 11-16 = 14 s; 11-19 = 15 s) | step mtimes, `2026-11-16_161242`/`2026-11-19_224125`/`2026-11-21_060609`/`_060934` |
| Tile walk in a crowded saves list (landing → list) | **~11–20 s** (find/step the tile; no park) | same runs |
| Hub verify + GAMEDAY → PLAY SEASON GAME → pregame card → READY | **~21–26 s** total (hub 7–15 s incl. header verify/settle; GAMEDAY→card ~7 s; card→READY **4–5 s**) | same runs |
| READY → kickoff (only for `--to kickoff`) | **~61 s** unattended intro measured 2026-11-13; **~87 s** live 2026-11-14; `--to kickoff` stops on the first opening-graphics frame | `MADDEN_PILOT.md` §5 and `BOOT_INTRO_TIMEOUT` |
| Full launch → pregame READY | **118 s** in `2026-11-16_161242_boot-game` (fast launch); **274 s** in `2026-11-21_060934_boot-game` (slow launch/apply); warm already-running `2026-11-19_224125` = **53 s** | `result.json` `started`/`minutes` and step mtimes |
| Direct-exe | one live attempt 2026-12-17 18:39:47: process seen +9 s, helper killed, **no window after 300 s** (stopped); earlier attempts refused before start | `2026-12-17_183947_launch`; `MADDEN_PILOT.md` §5.4 |

The prewarm's job is to hide the whole `pack + launch + cold boot + tile load + hub verify +
GAMEDAY/PLAY/READY` sum (roughly **1.5–2 min typical, up to ~5+ min on a pack switch**) before
the click.

## 2. PC pre-warm rehearsal (PC-1, 2026-12-18)

**Setup.** `pc:pc1` claimed at 00:41:36 EST after `advance-sim-log-hunt` released. Fresh clone
`CAREER-TUNE-PREWARM` from `CAREER-TUNE-FULL26` (sha256 `2d75b1a9…`, save header 2027 WEEK 2),
deleted afterwards. Pack `Mu Base` (already selected/applied; `datapath.old` read
`ModData\Mu Base`, manager_config sha `401dec80…` unchanged before and after; backed up in
scratch). Production saves were never loaded or written. A scratch wrapper ran the CLI with the
splash kill narrowed to `EALaunchHelper.exe`/`EALauncher.exe` only, so the splash dismissal
happened (`EALaunchHelper.exe` pid 67048 killed at 00:42:53) and `EADesktop.exe` was left alive.

**Command.** `boot-game --save CAREER-TUNE-PREWARM --pack "Mu Base" --to pregame --timeout 240
--launch-timeout 600 --launch-grace 120 --launch-stall 300` on run
`data/pilot_runs/2026-12-18_0043_seamless_prewarm`. Result: `status: ok`, `screen:
GAME_PREGAME_READY`, `screen_checks` cold-boot `FRANCHISE_LANDING`, load `HUB_WEEKLY`
(save week 2 == hub week 2), game-week 2027/2, gameday `PLAY SEASON GAME`, pregame
`GAME_PREGAME_READY`; `football_key: none`; `launch_route: mmc`, `launch_start: cmd-start`;
minutes 2.53 (started 00:42:07, READY at **150.9 s**). This is the leg-by-leg breakdown of the
actual warm (timestamps from the step `t`s and the splash receipt):

| Leg (actual checkpoints) | Duration |
|---|---:|
| start → `Madden27.exe` seen / splash helper killed (same poll) | **46.0 s** (00:42:07 → 00:42:53) |
| process seen → first game frame (window + load art: first look at 61.5 s) | **15.5 s** |
| cold boot frames: first look 61.5 s → TITLE_SCREEN 72.7 → ACCOUNT_ERROR 76.3 (Space) → FRANCHISE_LANDING 81.3 | **19.8 s** |
| landing → CURRENT FRANCHISES opened (right, Space) | **12.9 s** (81.3 → 94.2) |
| list → back to landing (backspace) → list again (right, Space) — the `_load_franchise` path backs out to the menu and re-enters once; observed redundant on a fresh landing | **14.3 s** (94.2 → 108.5) |
| final list → PROGRESSION_WARNING (Space at 114.1) → HUB_WEEKLY (124.6) (the "about 25 s" load) | **16.1 s** |
| hub verify (week/year) → GAMEDAY (Tab/Z at 140.8) | **16.2 s** |
| GAMEDAY → pregame card (right, Space at 146.9) | **6.1 s** |
| pregame card → READY (Space at 150.9) | **4.0 s** |
| **total start → `GAME_PREGAME_READY`** | **150.9 s** |

(Every look is a capture + OCR + classify of ~1–4 s on CPU OCR; e.g. 72 steps in 150.9 s.)

**Click → pregame visible.** The game was already parked on `GAME_PREGAME_READY`; the pilot's
last look left Madden foreground, and our simulated reveal click (`reveal_click.py`, same
`SetForegroundWindow` pattern) at 00:44:47 measured **0.0 ms** (already foreground). In a second
test with our "Mu Reading Sim" window foreground and Madden running, the same focus-only click
measured **10.7 ms** to foreground. No key, OCR, launch or menu followed the click; the pregame
was already drawn. `boot-game` recorded `football_key: none`.

**Focus steal in practice: it interrupts.** A second launch
(`data/pilot_runs/2026-12-18_0046_seamless_pointer_launch`) ran with a foreground probe that
created a small "Mu Reading Sim" window and forced it to the foreground every 3 s (Alt tap +
AttachThreadInput + SetForegroundWindow, the same mechanism the driver uses), logging every
foreground change. During the pilot's active drive, **every successful simulated return to Mu
was stolen back by the driver** at the next look/key: holds of **0.28, 4.15, 2.62, 0.66, 1.18,
0.41 s** (median 0.92 s), with Madden receiving the foreground at the next look. The raw
transition log of the rehearsal also shows foreground changing through other windows while a
same-desktop launch is in progress (`tasklist.exe`, `MMCModManager.exe`, `EADesktop.exe`,
`EALaunchHelper.exe`, a terminal, and a pre-existing Cheat Engine window), before Madden's own
first foreground at +71.5 s. So on one desktop the prewarm **cannot** run while JR is reading Mu:
his window loses focus every couple of seconds and the game ends in front. It is tolerable only
with a distinct focus window/desktop (or while Mu is hidden/unfocused and the user is not
reading), with the cooperative pause + restore-focus-on-park from §1.5.

**Proposed acceptance bar for the finished feature.**

1. **Click reveal:** when the prewarm state is `pregame_ready` for the current prewarm key
   (team, season, week, save sha256, pack fingerprint, presentation mode), `POST /game/launch`
   performs **zero launches, zero keys, zero looks** and brings the existing
   `GAME_PREGAME_READY` window to the foreground in **≤ 250 ms** (measured 10.7 ms focus-only;
   0.0 ms when already foreground); the visible frame is `GAME_PREGAME_READY`.
2. **Warm latency:** arm → `GAME_PREGAME_READY` completes without interaction in **≤ 180 s** on
   an already-applied pack (measured **150.9 s** on PC-1 with `Mu Base`), and **≤ 420 s**
   including a pack apply, with each leg in the receipt and the launch route/caps recorded.
3. **Focus:** **zero focus steals** attributable to the prewarm while Mu is the user's
   foreground window. Accept either a distinct Windows desktop/seat (no focus change on JR's
   desktop) or a same-desktop quiet/absence start with a cooperative pause that never calls
   `look`/`key` while Mu is foreground; after parking at READY the foreground is restored to
   the window that had it before the prewarm, until the click.
4. **Staleness / safety:** if the save sha256, next game/week, pack fingerprint or pending-move
   state changes before the click, or the TTL (15 min) expires, the click **never reveals the
   old screen** — it returns stale and falls back to the normal launch/boot path. Prewarm never
   touches a production save, never kills `EADesktop` (splash dismissal kills the EA helper
   holders only), keeps `--direct-exe` as an opt-in route with the same key/receipt and its
   applied-pack proof (direct-exe is not the default until its 2026-12-17 no-window failure is
   fixed), and keeps the production press distribution untouched until the click.

## 3. Startup landing pointer search

See [`STARTUP_LANDING_POINTER.md`](STARTUP_LANDING_POINTER.md) for the read-only attach method,
the boot-time files checked (including `datapath` and its neighbours), the memory snapshots, and
the positive/negative finding.
