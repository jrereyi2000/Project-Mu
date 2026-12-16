# Pilot steering rules: what is code, what is a hand-off

> **Moved to `docs/done/` on 2026-12-16 (housekeeping, `orchestrator-19`):** handoff note, archived.


JR, 2026-11-13, after the v0.43 halftime run and the `/steer` skill: which parts of the steering
rules can be decided **without the model in the loop**, and which of those still need to land.

**Landed:** `9a5b0c51` — `tools/madden_pilot/sim.py` (frame-only readers and predicates) and
`tests/test_madden_pilot_sim.py` (18 tests over real OCR captures, failing on the parent).
`4d981acf` — the 600 s capture (`win_agent.MAX_RECORD_S`, the per-command `win.call` timeout,
`spike.MAX_RECORD_S`, `tools/madden_pilot/capture.py`).

**Then landed too (2026-11-13, on JR's word — `build-pilot-step-advance` had no live session, so
its claim was taken over):** every item below is now in the pilot, with the tests named under each.
The section text is kept as the record of *why* each rule exists, and as the checklist an auditor
should read them against. Board: M-1212 (the sha).
- held press `0.4 s` in `navigate.Pilot.press` (by screen) — `tests/test_madden_pilot_nav.py`;
- the empty-OCR re-capture in `look` (twice) — same file;
- `jobs._wait_dead_ball` + the `_supersim_menu` mid-play retry — `tests/test_madden_pilot_steer_wiring.py`;
- `jobs.sim_to(quarter, stop_before_s=30)` with the crossing stop, and the guarded two-drive
  `_to_halftime` — same file;
- `watch-game --record-seconds N` through `capture.capture` (`_record_during_hold`) — same file;
- `catalog.json`: `GAME_PLAY_MODES`, `SIM_LIVE`, `PENALTY`, appended last so nothing is shadowed —
  `tests/test_madden_pilot_nav.py`;
- `MADDEN_PILOT.md`: the 1–600 s record row, the driver/nav row updates, `--record-seconds`, and
  §5.2 "Steering inside a game" pointing at `/steer`.

The stall recovery (item 5) landed as the **catalog entry + rule**, not as an automatic
`PLAY ALL DEFENSE` press: the sim's own `Q` menu is one key away, the choice of mode is the
steering model's, and pressing it unasked would be the kind of football decision the pilot does
not take. That is the one place this batch deliberately stopped short.

The rule of thumb this follows: **code owns what is true of one frame** (which menu, whose ball,
which speed, is the clock readable) **and what is mechanically irreversible** (a tap that does
nothing, a sim step that can cross a quarter). **The model owns what it wants and what it saw** —
which moment matters, what played on screen, an unexpected screen, giving up.

---

## 0. Already landed: the state reader and the frame hash (`d9a7d07d`)

`sim.game_state(frame)` names `play_call` / `preplay` / `kickoff` / `live` / `cutscene` /
`not_in_game` from a few word tests, and `sim.between_plays(frame)` is the gate SUPER SIM needs
(it only opens between plays). `framediff.average_hash` / `changed` / `stable` answer "is this the
same picture as a moment ago?" in a resize, and `win_agent look --hash` returns it — pair it with no
`--ocr` for a hash-only look.

**The wiring that makes it faster is still yours:** `navigate.Pilot.look` should carry the hash
through (`Frame.hash`), a polling loop should ask `framediff.changed(...)` instead of OCR-ing every
frame, and every in-game press should wait for `sim.between_plays(frame)` first. That turns a
"press, then OCR, then think" loop into "press, then hash-poll until the picture changes".

## 1. `navigate.py`: a held press in-game (highest payoff, ~10 lines)

`press(self, key, hold=0.08, ...)` is a **tap**, and in-game a tap only moves the highlight.
Measured 2026-11-13: play-call rows, supersim rows and the snap all ignored 0.08 s and answered a
0.4 s hold. This single default is the difference between a run and a delay-of-game loop.

```python
GAME_HOLD_S = 0.4                       # JR, 2026-11-13: in-game activation needs a hold
GAME_SCREENS = ("GAME_PREGAME_READY", "GAME_KICKOFF", "GAME_KICKOFF_RECEIVE",
                "GAME_PLAY_CALL", "PAUSE_MENU", "SUPERSIM_MENU", "SUPERSIM_JUMP_FORWARD")

def press(self, key, hold=None, wait=0.6, times=1, _confirm=False):
    if hold is None:
        hold = GAME_HOLD_S if self.screen in GAME_SCREENS else 0.08
    ...
```

Test: a press on `GAME_PLAY_CALL` passes `--hold 0.4` to the driver (fake driver captures argv);
a press on `HUB_GAMEDAY` still passes 0.08.

## 2. `navigate.py`: an empty OCR frame is a miss, not a state

`look()` classifies whatever it captured. Windows OCR returns `words: []` at random — two such
frames stopped `watch-game --to halftime` tonight (`re-reading the highlight on GAME_PREGAME_READY
landed on UNKNOWN`; `the receiving kickoff frame has no readable scorebug clock`).

```python
from tools.madden_pilot import sim
for attempt in range(OCR_RETRIES + 1):          # OCR_RETRIES = 2
    ...capture and build Frame...
    if not sim.ocr_looks_empty(frame) or attempt == OCR_RETRIES:
        break
```

Test: a fake driver returns one empty frame then a real one; `look()` returns the real screen and
records one retry. A persistently empty frame still classifies as before (no new behaviour).

## 3. `jobs.py`: SUPER SIM only between plays (JR's rule)

`_supersim_menu` currently stops when the row is absent. It should treat "pause menu without
SUPER SIM" as *paused mid-play* and retry: resume, wait for the dead ball, pause again.

```python
def _supersim_menu(pilot, timeout=..., tries=3):
    for _ in range(tries):
        ...
        if screen == "PAUSE_MENU" and sim.paused_mid_play(pilot.frame):
            jobs._pin_highlight(pilot, "RESUME")
            pilot.confirm_on("PAUSE_MENU", "RESUME", wait=2.0)
            _wait_dead_ball(pilot)              # clock_stable across two looks, bounded
            pilot.press("esc", wait=2.0)
            frame, screen = wait_known(pilot, ["PAUSE_MENU"], ..., what="the pause menu")
            continue
        break
```

Test: a scripted Madden whose first pause menu has no SUPER SIM row, then a dead ball, then the
full menu; `_supersim_menu` reaches `SUPERSIM_MENU` with one resume. Parent: stops `Stuck`.

## 4. `jobs.py`: `sim_to(quarter, stop_before_s=30)` — the crossing rule

Every `/steer` paragraph about "don't cross the boundary" is `sim.sim_step_for` plus a loop. A
coarse step must be refused inside the last 90 s, and at 30 s the run hands over to live play.

```python
def sim_to(pilot, quarter, stop_before_s=30):
    while True:
        clock = read_game_clock(pilot.look()[0])
        step = sim.sim_step_for(clock, quarter, stop_before_s)
        if step == "stop":
            return clock                      # caller takes over in live play
        if step == "coarse" and _possession_stable(pilot):
            _supersim_jump(pilot, "CHANGE OF POSSESSION")
        else:
            _supersim_press(pilot, "JUMP TO NEXT PLAY")
        after = read_game_clock(pilot.look()[0])
        if after and clock and after["quarter"] != clock["quarter"]:
            pilot.stop(f"the sim crossed Q{clock['quarter']} -> Q{after['quarter']}: a broadcast "
                       f"segment there was skipped, so this run cannot answer for it", Stuck)
```

Test: a scripted sim that would cross, with a clock at 20 s, must not press a coarse step and must
report the crossing rather than continue.

## 5. `jobs.py`: the 0:02 stall

Five delay-of-game flags at `0:02` (1st & 25 → 44) froze the game clock; the half could not end
until the CPU took an offensive snap. Detection is `sim.sim_view(frame) == "penalty"` plus an
unchanged clock across three looks; the fix is the sim's own play mode.

```python
if penalty_frames >= 3 and sim.clock_stable(first_clock, last_clock):
    _open_play_modes(pilot)                  # SUPER SIM -> Q
    _choose(pilot, "PLAY ALL DEFENSE")       # the CPU takes every offensive snap
```

Test: three penalty frames then the play-mode chooser; the job pins `PLAY ALL DEFENSE` and returns
to live play. Parent: keeps pressing the snap into the loop.

## 6. `jobs.py` + `capture.py`: a capture a job owns

`watch-game --record-seconds N` should start `capture.capture(dir, seconds=N)` **on the `ready.json`
marker** (before the hold, i.e. before the last snap) and stop when the frame after the hold is
play again. The 600 s cap is already in place; this is the wiring.

Test: a fake job writes `ready.json`, the capture starts within one poll (`capture.wait_for_frames`),
and `--record-seconds` outside 1..600 is refused.

## 7. `catalog.json`: the three screens tonight's run had to read by eye

- **`PENALTY`** — the referee close-up with a `FLAG` banner (`FLAG` alone, no `RESUME`), with a
  `never_select`-style policy of pressing nothing but Space on a dismiss label.
- **`GAME_PLAY_MODES`** — `PLAY KEY MOMENTS` / `PLAY FULL GAME` / `PLAY ALL OFFENSE` /
  `PLAY ALL DEFENSE` (`sim.sim_view` already names the words).
- **`SIM_LIVE`** — the animating sim view: the footer's `JUMP TO NEXT PLAY` + `SPEED:` (OCR drops
  the spaces: `JUMPTONEXTPLAY`), which is where `JUMP TO NEXT PLAY` may be pressed.

Also worth a per-screen note: the research stack's `MU CHANNEL STARTUP PROBE` overlay prints over
the left-hand menu column, so a whole-menu `any` test can fail on a screen that is plainly up.
Matching the row words that are *not* under the overlay (or restricting OCR to the menu band) is
the robust fix.

## 8. `docs/reference/MADDEN_PILOT.md`

- §1's record row: **1–600 s**, and point at `tools/madden_pilot/capture.py`.
- A short §5.2 "Steering in a game" that points at `/steer`
  (`.claude/skills/steer/SKILL.md`) rather than restating it: fast sim → play-by-play at 30 s →
  live play, the held press, the sim-only-between-plays rule, the 0:02 stall, possession from the
  marker, the 600 s capture.

---

## For the auditor

The landed half (`9a5b0c51`) is frame-reading only: no key is pressed, no game is opened, no file
outside `tests/fixtures/pilot_sim/` is read. The honest limits to check are (a) `sim_view` matches
on words, so a screen that OCRs badly still reports None — the readers are a fast path, not a
replacement for the catalog; (b) `possession_side` assumes the scorebug is centred, so a different
HUD layout needs a width-aware version; (c) `sim_step_for` trusts the clock it is given, and a
misread clock is still possible (`read_game_clock` refuses to guess digits, which is why).
