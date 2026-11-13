---
name: steer
description: Drive Madden 27 in-game through tools/madden_pilot to reach a moment worth inspecting — fast sim through whole quarters, then play-by-play to the last ~30 seconds of the quarter or the event, then the last snaps in live play — and capture the whole segment end to end with the driver's recorder. Encodes the rules measured on JR's PC (broadcast segments only play in live play, a sim never plays them; every in-game press is a HELD press, not a tap; the delay-of-game stall at 0:02, and that PLAY ALL DEFENSE sims the clock past the boundary so it skips the very segment you came to see — only a CPU offence in live play ends a half with the show playing; 600 s captures; the OCR traps). Use when JR runs /steer <the moment to inspect>, or asks to sim to a halftime, a quarter end, the two-minute warning or a postgame and record what plays.
argument-hint: <the moment to inspect and the fixture, e.g. "full halftime, CAREER-TUNE-HALF week 10 CAR at NO">
---

# /steer

Task: $ARGUMENTS

Steering is the in-game half of the pilot: `watch-game` starts a game and holds still, `sim-season`/`advance` move a franchise a week at a time, and **this** is how to move *inside* a game — to a halftime show, an intro, a replay wipe, a quarter's end — without missing the thing you came for.

Read `docs/reference/MADDEN_PILOT.md` first (the keys, the catalogued screens, the jobs, the guards). Run everything from the main checkout `/home/jrereyi/Project-Mu` with `.venv/bin/python3`. Runs go in `data/pilot_runs/<stamp>_<job>/` (git-ignored).

## The one rule that decides everything

**A broadcast segment plays only when the game reaches it in LIVE play. A sim never plays it.**

Whatever you came to watch — a halftime show, a quarter-break bumper, an outro, a replay wipe — is skipped when the clock reaches it inside super-sim. Measured five times on 2026-11-13: `CHANGE OF POSSESSION` and bulk `JUMP TO NEXT PLAY` both carried Q2 into Q3 and **no halftime show played at all**. So the whole job is: sim to just before the moment, then get the clock to cross zero **in live play**.

## The steering loop

1. **Fast sim through what you are not inspecting.** Nothing to see in Q1? `NEXT QUARTER`. Nothing to see on this drive? `CHANGE OF POSSESSION` (one press = one drive, 1–3.5 min of clock).
2. **Stop the coarse sims ~30 seconds before the moment** — the last 30 s of the quarter, or 30 s before the event. This is JR's rule and it is not negotiable: leaving the play-by-play sim at two minutes and fumbling live is how the half stalled.
3. **Play-by-play from there**, one `JUMP TO NEXT PLAY` per play, with a look between presses, until the clock is where you want it (the last snap, or the play that ends the quarter).
4. **Hand over to live play** (`BACK` out of super-sim) at the moment you can still control it, and let the clock run to zero there. If your team is on offence you must snap; if the CPU has it, do nothing (see "Ending a half").
5. **Capture across the whole thing** (below), started *before* the last snap.

Never let a sim begin a press that can cross the boundary you are protecting. Ask "can this one sim end past 0:00?" — if yes, use a smaller step.

## The sim screen, as measured

`PAUSE_MENU` → **SUPER SIM** opens `SUPERSIM_MENU`. Two things decide whether it is there: it exists **only between plays** (pause mid-play and the row is absent — resume, let that play end, pause again), and the probe overlay can hide its text (see traps):

| Place | What it is | Keys |
|---|---|---|
| `SUPERSIM_MENU` left column | `CUSTOM PLAY OPTIONS`, `JUMP TO NEXT PLAY`, `JUMP FORWARD` | Space activates the highlighted row (**hold**, below) |
| `JUMP FORWARD` submenu | `CHANGE OF POSSESSION`, `NEXT QUARTER`, `END OF GAME` | opens with CHANGE OF POSSESSION selected |
| Sim footer | `SELECT` / `SPEED: FAST|NORMAL|SLOW` / `BACK OPTIONS` | **`Q` opens ADJUST SUPER SIM SPEED** (FAST/NORMAL/SLOW) |
| Live sim view (mid-play) | the play animating, `JUMP TO NEXT PLAY` in the footer | `Q` here opens **`PLAY KEY MOMENTS` / `PLAY FULL GAME` / `PLAY ALL OFFENSE` / `PLAY ALL DEFENSE`** |
| Scorebug on any sim frame | **possession = the team under the `1ST & xx` marker** (JR) | read it, do not leave the sim to check |

`NEXT QUARTER` from Q1 lands at **Q2 11:00** on this build (not 15:00). `JUMP TO NEXT PLAY` is one play, but at FAST one press can chain a whole series — measured 1:27 → 0:45 on a single press — so at FAST, only press when you can afford an unknown number of plays. That is why the last 30 s are play-by-play or live, never FAST bulk.

## The in-game activation quirk (the biggest trap)

**A Space *tap* only moves the highlight. A HELD press activates.** Measured 2026-11-13: `win_agent key --name space` with its default 0.08 s hold did nothing in-game — play-call rows, supersim rows and the snap all ignored it — while `press("select", hold=0.4)` picked the play, opened menus and **snapped the ball**.

- Driver level: `--hold 0.4` (0.4–0.5 s) on `tools/madden_pilot/win_agent.py` (through the `tools/madden_pilot/win.py` wrapper), and `Pilot.press(..., hold=...)` takes it.
- A picked play then needs **~1 s** before the snap press (JR: one second, not three) — the team has to break the huddle.
- A tap that "did nothing" is not a hang and not an OCR problem: it is the wrong press. Do not press again blindly; look, then hold.

## Ending a half (and the 0:02 stall)

You will be on one of two sides, and they are not symmetric:

- **CPU on offence (you on defence):** press nothing. The CPU snaps, the game clock runs, the half ends in live play — this is the reliable route and the one that produced the only full halftime footage on 2026-11-13.
- **You on offence:** you must snap. Pick (hold), one second, snap (hold). If the play clock expires, the penalty **stops the game clock**: measured five delay-of-game flags at `0:02` (1st & 25 → 35 → 40 → 43 → 44) with the clock never moving. A half can hang there forever.
- **If it stalls, and you still need the broadcast segment: do NOT reach for `PLAY ALL DEFENSE`.** Those modes hand the CPU's snaps back to the game **as sims** — measured 2026-11-13, `PLAY ALL DEFENSE` carried Q2 0:32 to Q3 10:12 and **no show played**. They break a stall by simming past it, which destroys the thing you came to inspect. They are only for a run that does not need the segment.
- **The reliable way to end a half and still see the show:** get the **CPU on offence in live play** and press **nothing at all**. Measured: 2:08 of clock ran out on the CPU's own snaps, a field-goal attempt at 0:02, and the show played. If your own team has the ball at the end and a held press will not get the snap off, the half cannot end the way you need — report that instead of simming it away.
- **If the pause menu has NO SUPER SIM row, you paused during a play** (JR). Super Sim exists only *between* plays — pausing mid-play, in a huddle, or on a penalty/dead-ball moment gives you the short menu without it. `RESUME`, wait for **that** play to end (do not press anything else), then pause again and the row is back. Do not conclude the sim is unavailable, and do not hunt for it in a mid-play menu.

## Capturing the segment

One call, ten minutes, started before the last snap:

```python
from tools.madden_pilot import capture
result = capture.capture("data/pilot_runs/<stamp>_steer/halftime", seconds=600, fps=5, width=960)
# {"seconds": 600, "bursts": 20, "frames": 3000, "first": ..., "last": ..., "error": None}
```

- **The cap is 600 s in one capture** (`win_agent.MAX_RECORD_S`; raised from 30 s on 2026-11-13 because a halftime show alone runs **over three minutes** and a 180 s capture lost the ending). `burst_s=600` asks one driver process to hold the window; the default chains 30 s bursts into `b000/`, `b001/`… and keeps a failed burst's frames.
- **Cost:** ~28 MB a minute at 5 fps/960 px/quality 80 → **~280 MB for ten minutes**. Captures are temporary; delete them at session end unless they are the evidence for an owed verdict.
- **Keep recording after the moment**: through the return to play (the second-half kickoff, the next down) so the closing is provably the closing. Stop when the next screen is unmistakably play.
- **Analyse in two passes**: a coarse contact sheet of the whole capture (one frame every ~3 s), then a fine sheet at 1 s steps around every big frame-to-frame diff. Identify branding on the *frame*, never from the run's metadata.

## Loading one specific save: park the rest

The load is the fragile half of any run: `boot-game` walks CURRENT FRANCHISES and OCRs the bordered tile's name (`CAREER-TUNE-P4A`'s tile reads `TUNE-UA`), and a lost arrow once opened the previous save. If **only the target save is in the saves folder** there is one tile, so there is nothing to search for — that is `--park-saves` (JR's idea, 2026-11-13; `docs/reference/MADDEN_PILOT.md` §5.1):

```bash
.venv/bin/python3 -m tools.madden_pilot boot-game --save CAREER-TUNE-<name> --to kickoff --park-saves
```

- It moves every save **except the target and its `<save>-AUTOSAVE`** into `<saves>/../Mu Saves Parked/<stamp>/` with a `manifest.json`, loads the one tile, then **restores it in a `finally`** on every path (success, hand-back, refusal, exception). `result.json`'s `park` block and `park.json` record what moved and what came back; `solo` says whether the one-tile read actually did the load or it fell back to the walk.
- **Opt-in on purpose** — the default stays un-parked until the live kickoff acceptance and JR's word after the audit. Pass the flag; never flip a default yourself.
- **While saves are parked, no other session starts a PC job** (the `CLAIM · Madden PC` already covers it): Madden cannot see a parked folder.
- **If the run is killed, the saves stay parked.** `restore-saves` puts the newest unrestored park back (or `--manifest <park folder>`); every pilot job that touches the saves folder, `launch` included, runs that same recovery at start-up, so a stale park is usually repaired by the next run — or the job refuses and names `restore-saves`. Never start a run over an unrestored park, and never "clean up" by deleting one.

## Traps and symptoms (everything that bit us)

| Symptom | Cause | What to do |
|---|---|---|
| A sim jumps Q2 → Q3 and the halftime show never plays | the show only plays in live play | stop simming ~30 s before the boundary; hand over to live |
| Presses do nothing; the play clock expires | tap instead of a **held** press | `--hold 0.4`; then look before pressing again |
| The franchise list has 170 tiles and the tile OCR reads wrong (`TUNE-UA`) | the load walks and OCRs a bordered tile | `boot-game --park-saves` leaves one tile; read `solo` in `result.json` to see whether it did |
| The pause menu has **no SUPER SIM row** | you paused **during a play** — the sim only opens between plays (a dead-ball/penalty moment counts as during) | `RESUME`, wait for that play to end, pause again; the row returns |
| Clock frozen at `0:02`, penalties stacking | delay of game stops the game clock | get the **CPU on offence in live play** and press nothing (2:08 → 0:00 measured). `PLAY ALL DEFENSE`/`PLAY FULL GAME` break the stall **by simming**, so they also skip the show — only for a run that does not need the segment |
| `SUPERSIM_MENU`/`PAUSE_MENU` classify `UNKNOWN` | a research mod's `MU CHANNEL STARTUP PROBE` overlay prints over the menu column | navigate by the footer and the scorebug, one verified press at a time; report the screen for a catalog override |
| A look returns `words: []` on a frame that plainly shows text | empty OCR frame (interop/OCR flake) | look again; never treat it as a state change. This is what stopped `watch-game --to halftime` twice |
| `the receiving kickoff frame has no readable scorebug clock` | `read_game_clock` missed stylised digits | same class of miss; read the scorebug yourself and hand over |
| `re-reading the highlight … landed on UNKNOWN` | the re-look hit an empty OCR frame; `unreadable_selection: stop` refused to press | look again; the refusal is correct, not a bug to work around |
| A clock "reading" belongs to another game | the bottom Broadcast Ticker is another game's score | the real clock is the main scorebug, never the ticker (rows below 0.965 × height) |
| Escape does not reach the pause menu | a sim is still running | `BACK` to leave the sim first, then Escape |
| `watch-game --to halftime` cannot reach the hold | the recipe needs a live Q2 clock and this pack's OCR misses it | drive it by hand with this skill and report the job's stop |
| Capture ends mid-show | 30 s cap (pre-2026-11-13) | use `capture.capture(..., seconds=600)` and start before the last snap |

## Safety, unchanged from `/madden`

- **Ask JR for the PC, and take `CLAIM · Madden PC` on the board** before any PC action; release it in your final NOTICE even if the run failed.
- **`CAREER-TUNE-*` clones only**, and never while `pipeline.watch_save` runs (a clone keeps the real franchise's LeagueID). Never `CAREER-MUBASE`; a `CAREER-MU*` save only through `sim-season --managed` with JR's word.
- **Never install or reorder a pack** for a run. Launch the pack by name (`launch --pack <name>`), and prove what was applied from `ModData/<pack>/Data/mods.json` — configuration is not proof of application. **Never the generic installer** for a research stack.
- **Never kill Madden or the Mod Manager** unless JR asks; if you find Madden running on another pack, close it and relaunch by name rather than overriding its ModData.
- **Never leave saves parked.** If a run dies mid-park, `restore-saves` before anything else (every saves-folder job recovers it at start-up, and refuses if it cannot); while a park is live, no other session starts a PC job.
- **Leave the PC in a named state** and say so: which screen, which save, whether `<save>-AUTOSAVE` was written.
- Quitting a live game is `Escape → PAUSE_MENU → QUIT GAME → EXIT GAME → YES - EXIT TO MENU` (TUNE only); if the pause menu will not open, leave the sim first.
- Keep every step JSON, `result.json`, `ready.json`, clip and contact sheet under your own run directory.

## Worked recipe — a full halftime (the fixture that started this)

1. `launch --pack HudFranchiseNative` (cold), then check `ModData/HudFranchiseNative/Data/mods.json` names the intended mods and not a disabled one.
2. Fixture: `clone-save --from CAREER-MU2026 --to CAREER-TUNE-<name>`, `sim-season --save CAREER-TUNE-<name> --to "week 10" --auto` (`--auto` for the whole sim; with no flag a job runs one step and hands back); confirm the matchup from the save's own games table.
3. `boot-game --save CAREER-TUNE-<name> --to kickoff --park-saves` (cold: let it launch; warm: add `--no-launch`), so the franchise list holds one tile and the load cannot pick the wrong save; if it hands back, the manual route is hub → PLAY SEASON GAME → pivot → READY → kickoff.
4. Pause → SUPER SIM → FAST → `NEXT QUARTER` (Q2 11:00) → `CHANGE OF POSSESSION` ×2–4, one at a time with a look, to about **3:00**.
5. `JUMP TO NEXT PLAY` at FAST, one press at a time with a look, down to **about 0:45**; read possession each time.
6. If the **CPU has the ball**: `BACK` out of the sim and press nothing — the CPU runs the clock out in live play.
   If **you have it**: `BACK`, pick (hold), one second, snap (hold). If the play clock expires and the snap will not register, the half will not end in live play — do not fix that with `PLAY ALL DEFENSE` (it sims the clock past the boundary and the show never plays); report it.
7. `capture.capture(dir, seconds=600, fps=5, width=960)` running since before step 6.
8. Keep recording through the show and the second-half kickoff; then quit the game and the franchise, and report what played, in order, with branding named from the frames.
