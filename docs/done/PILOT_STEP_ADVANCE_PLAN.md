# Agent-Driven In-Game & Season Step Advance Plan

> **Moved to `docs/done/` on 2026-12-16 (housekeeping, `orchestrator-19`):** built (all three waves landed 2026-11-13).


**Written:** 2026-11-13
**Author:** Gemini 4 Hydrogen (`gemini-4-hydrogen-high`)
**Status:** approved by JR (2026-11-13); **built** — all three waves landed (DeepSeek `/execute-plan`, label `build-pilot-step-advance`: `627df16e`/`f18c0e6b` wave 0, `a1674d52` wave 1, `b7ba0be1`/`8dec3439` wave 2, docs follow-up `381e7596`)
- **As built (U2, `f18c0e6b`):** `SUPERSIM_MENU` matches on **any one** intact cue (JUMP FORWARD, CUSTOM PLAY OPTIONS, SIM SETTINGS, CHANGE SPEED) and does **not** require `CANCEL SIM` or `SPEED: FAST` — no captured static menu shows `CANCEL SIM`, and both also appear on the play-call screen during sim playback, where naming `SUPERSIM_MENU` would be wrong; the jump-forward rows (change of possession / next quarter / end of game) are in `none`, so the two screens cannot collide. `screens.extract_clock` returns the §2.1 `clock` object (`quarter`, `clock`, `quarter_num`, `seconds`, `source`) and U3 maps its four fields onto `read_game_clock`'s contract; `extract_time_words` returns `{"text","row","cx"}` dicts. The plan's cited `drive/steps/0004_UNKNOWN.json` had been overwritten by later runs, so the tests carry both that file's current line set and the surveyed probe-overlay line set.

---

## 0. Survey

Evidence comes from the failed halftime run in `data/pilot_runs/2026-11-13_halftime-v043/`, `AGENT_CONVERSATION.md` (`M-1143`, `M-1144`), and the existing pilot codebase:

- **Why the fixed script stalled in `data/pilot_runs/2026-11-13_halftime-v043/`:**
  1. **Transient blank frame during `watch-game` pregame (`watch-game/stop.json`, `watch-game/steps/0022_GAME_PREGAME_READY.json`, `0023_UNKNOWN.json`):** At step 22, `GAME_PREGAME_READY` had `READY` highlighted; at step 23 (`navigate.py:246-250`, `unreadable_selection: "stop"`), the re-read caught a transition frame with `lines: []`, `words: []`, which raised `PilotStop(Stuck)` (`"re-reading the highlight on GAME_PREGAME_READY landed on UNKNOWN"`) and aborted the entire run.
  2. **Clockless kickoff screen (`watch-game2/stop.json`, `watch-game2/steps/0019_GAME_KICKOFF_RECEIVE.json/.png`):** The receiving start reached `GAME_KICKOFF_RECEIVE` with kickoff return cards and `Kickoff :06` play clock, but no scorebug quarter/game clock yet. `jobs.read_game_clock` (`tools/madden_pilot/jobs.py:276-330`) returned `None`, causing `watch-game2` to abort immediately (`"the receiving kickoff frame has no readable scorebug clock; not sending any key to a kick state nobody has measured"`).
  3. **Diagnostic overlay mangling `SUPERSIM_MENU` (`drive.py`, `drive/steps/0004_UNKNOWN.png/.json`..`0018_UNKNOWN.png`):** An ad-hoc operator script (`drive.py`: `"One guarded pilot action per call, so the v0.43 halftime run can be driven step by step"`) had to be written by `halftime-v043-test` to step manually past Q1 (`10:56 1ST` in `0001_GAME_PLAY_CALL.png`). On `SUPERSIM_MENU` (`0004`–`0018`), the v0.43 `MU CHANNEL STARTUP PROBE` debug overlay sat over top-left menu rows (`"JUMP TO NEWeeKType"`, `"JUMP FOMatch"`). Because `tools/madden_pilot/catalog.json:285-287` requires `"all": ["JUMP FORWARD"]`, all 15 frames classified as `UNKNOWN` even though the lower Supersim controls (`"SPEED:"`, `"CANCEL SIM"`, `"CHANGE SPEED"`, `"QUIT"`, `"SIM SETTINGS"`) OCR'd cleanly.
  4. **Stacked ScoreHud clock & rigid `_to_halftime` loop (`drive/steps/0002_UNKNOWN.png/.json`, `tools/madden_pilot/jobs.py:1962-2021`):** Later at `7:42 1ST`, `HudFranchiseNative` stacked the clock (`7:42`) vertically above `1ST`, and Windows OCR dropped `7:42` (`lines` contained only `"1ST"`, `"4TH DOWN"`, `"SPEED: FAST CANCEL SIM"`). `jobs.read_game_clock` (`jobs.py:302-330`) only accepts `same_row` or horizontally-to-the-right (`0 <= gap <= 250`) pairing, returning `None`. Meanwhile, `_to_halftime` (`jobs.py:1962-2021`) hardcodes `NEXT QUARTER` -> `CHANGE OF POSSESSION` x2 -> up to `320` (`HALFTIME_MAX_PLAY_PRESSES`) synchronous `JUMP TO NEXT PLAY` presses (blocking up to `SUPERSIM_SIM_TIMEOUT = 180` s per jump and dying on `HALFTIME_BLIND_READS = 10`).

- **Existing pilot jobs & rigid loops (`tools/madden_pilot/jobs.py`, `navigate.py`, `__main__.py`, `docs/reference/MADDEN_PILOT.md`):**
  - `sim_season` (`jobs.py:1497-1613`): Multi-week `while` loop invoking `_sim_one_week` (`jobs.py:1197-1227`), `_simulate_draft` (`jobs.py:1234-1252`), coach-progress handling, and autosave copying (`SIM_TIMEOUT = 240` s) in a single blocking process.
  - `advance` (`jobs.py:1617-1692`): Single-stop bundled script that runs `_load_franchise` + `_sim_one_week` + autosave copy + `_leave_franchise` in one unbroken script.
  - `watch_game` (`jobs.py:2184-2272`): Bundled script spanning `_open_game` (`:1708-1727`), `_start_game` (`:1730-1766`), `_to_halftime` (`:1962-2021`) or `_supersim_menu` (`:1868-1899`), `_write_ready` (`:1769-1795`), hold sleep, and `_quit_game` (`:2024-2054`).
  - `Pilot` (`tools/madden_pilot/navigate.py:76-443`): Tracks `step = 0`, `last_known`, and `loaded_franchise` in-process only; `Pilot.stop` (`:420-443`) writes `stop.json` and raises `PilotStop` on `Stuck` or `Unknown`.

- **Existing hand-back & cross-process state precedents in the repo:**
  - `boot-game` (`jobs.py:2276-2490`): `HANDBACK_FILE = "handback.json"`, `HANDBACK_NEXT`, and `_boot_handback` (`:2304-2324`) write `handback.json` (`status: "handback"`, `kind`, `reason`, `screen`, `last_known`, `screenshot`, `step`, `next`, `time`), remove `stop.json`, and return exit code `2` via `__main__.py:648-650`.
  - `spike-*` (`tools/madden_pilot/spike.py:9-10`, `__main__.py:662-792`): Persists session state in `<run>/state.json`, reloads it on every CLI invocation (`spike-start`, `spike-look`, `spike-key`, `spike-confirm`, `spike-goto`), returns one structured JSON observation per call, and enforces code-level safety guards (`SpikeGuard`) so stopped sessions refuse further key presses.

- **Batch callers depending on pilot CLI verbs:**
  - `engines/tuning/season_loop.py:205,222` shells out to `python3 -m tools.madden_pilot sim-season` and `advance` in its weekly tuning walk.
  - `engines/tuning/supersim_loop.py:265` shells out to `python3 -m tools.madden_pilot sim-season`.
  - `tools/mod_check/runner.py:1346-1351` spawns `python3 -m tools.madden_pilot watch-game --save ... --to ... --hold-seconds ... --run-dir ... --ready-token ...` and polls `ready.json`.

---

## 1. Scope

**In:**
- Replace monolithic execution inside `watch-game`, `sim-season`, and `advance` with a shared **stepped state-machine engine** (`tools/madden_pilot/step_advance.py`) where each invocation performs **one bounded step** (or hands back immediately at the chosen step boundary) and writes `handback.json` + persistent `step_state.json`.
- Add agent-callable step primitives (`step-start`, `step-do`, `step-status`) plus `--step` / `--resume` (and `--auto` compatibility loop for batch callers) across `tools/madden_pilot/__main__.py` and `tools/madden_pilot/jobs.py`.
- Persist and restore `Pilot` session state (`step`, `last_known`, `loaded_franchise`, save-class policy, forbidden rules) across separate CLI invocations via `navigate.py` + `step_advance.py`.
- Harden clock OCR (`screens.py`, `jobs.read_game_clock`) for vertically stacked `HudFranchiseNative` scorebugs and report raw non-ticker `time_words` in every `handback.json`.
- Make `SUPERSIM_MENU` in `catalog.json` tolerant of top-left diagnostic overlays (`SPEED:` + `CANCEL SIM` lower-panel cues without breaking `SUPERSIM_JUMP_FORWARD`).
- Update unattended callers (`engines/tuning/season_loop.py`, `engines/tuning/supersim_loop.py`, `tools/mod_check/runner.py`) to run via the step engine (`--auto` or step loop) and surface `handback.json` cleanly if halted.
- Update `docs/reference/MADDEN_PILOT.md` and `.claude/skills/madden/SKILL.md`.

**Out:**
- `boot-game` (`P8-12` cold-boot / kickoff handback path and `--park-saves`) — keep its behavior, defaults, and `handback.json` semantics intact.
- `catch-up` live-mirror loop and `sim-season --managed` (`P7-00e`) franchise-closing contracts — their save-name / watcher / calendar-year guards stay intact; `--managed` keeps its single-guard entry contract unless `--step` is requested.
- Mod / pack / `HudFranchiseNative` changes (Wait/Scorebug layout or removing `MU CHANNEL STARTUP PROBE` overlay belongs to mod work, not the pilot).
- Direct save-file writes, `MADDEN_SAVES_DIR` mutations outside existing autosave copy points, or PC runs during this plan.

---

## 2. Design

### 2.1 Persistent Session Directory (`run_dir`) & State (`step_state.json`)

Every stepped run owns one `run_dir` (e.g. `data/pilot_runs/<timestamp>_<mode>/` or `--run-dir PATH`), containing:
- `steps/NNNN_<screen>.png` and `.json` — monotonically numbered across separate CLI calls via `Pilot(..., initial_step=state.step, initial_last_known=state.last_known, initial_loaded_franchise=state.loaded_franchise)`.
- `step_state.json` — reloaded and atomically overwritten (`tmp` + `os.replace`) on every invocation:
  ```json
  {
    "version": 1,
    "session_id": "20261113-0500-watch-game",
    "mode": "watch-game",
    "phase": "IN_GAME",
    "save": "CAREER-TUNE-V043",
    "target": "halftime",
    "pack": "Mu Mod Check",
    "managed": false,
    "allow_play_season_game": true,
    "step_count": 24,
    "boundary": "action",
    "status": "handback",
    "loaded_franchise": "CAREER-TUNE-V043",
    "last_known": "SUPERSIM_MENU",
    "last_screen": "SUPERSIM_MENU",
    "last_clock": {"quarter": "1ST", "clock": "7:42", "quarter_num": 1, "seconds": 462, "source": "ocr_vertical"},
    "last_week": {"year": 2026, "week_index": 10, "week_type": "REGULAR", "label": "WEEK 10"},
    "hold_seconds": 60.0,
    "ready_token": "tok-123",
    "history": [{"step": 24, "action": "key", "arg": "escape", "screen_before": "GAME_PLAY_CALL", "screen_after": "PAUSE_MENU", "ok": true, "elapsed_s": 0.9}],
    "updated_at": "2026-11-13T05:01:12-05:00"
  }
  ```
- `handback.json` — written whenever a step completes in handback mode or pauses for an agent decision. Backward-compatible superset of `jobs._boot_handback`'s schema (`jobs.py:2310-2322`):
  ```json
  {
    "status": "handback",
    "kind": "StepHandback",
    "reason": "step complete on SUPERSIM_MENU",
    "screen": "SUPERSIM_MENU",
    "last_known": "SUPERSIM_MENU",
    "screenshot": "/abs/path/steps/0024_SUPERSIM_MENU.png",
    "step": 24,
    "next": [
      "step-do --run-dir <dir> --action confirm --target \"CHANGE OF POSSESSION\"",
      "step-do --run-dir <dir> --action key --key backspace",
      "step-do --run-dir <dir> --action wait --seconds 5"
    ],
    "time": "2026-11-13T05:01:12-05:00",
    "session_dir": "/abs/path/run_dir",
    "mode": "watch-game",
    "phase": "IN_GAME",
    "target": "halftime",
    "last_action": {"action": "key", "arg": "escape", "ok": true, "elapsed_s": 0.9},
    "clock": {"quarter": "1ST", "clock": "7:42", "quarter_num": 1, "seconds": 462, "source": "ocr_vertical"},
    "time_words": [{"text": "7:42", "row": 0.04, "cx": 0.50}, {"text": "1ST", "row": 0.06, "cx": 0.50}],
    "week": {"year": 2026, "week_index": 10, "week_type": "REGULAR", "label": "WEEK 10"},
    "ocr": {"lines": ["SUPERSIM", "SPEED: FAST", "CANCEL SIM"], "highlight": "JUMP FORWARD"},
    "stopped": false
  }
  ```
- `result.json` — written only when `mode` finishes cleanly via `--action finish` (or when `--auto` reaches its goal) with `status: "ok"`.
- `stop.json` — written **only** on hard safety blocks (`Forbidden`, save-policy refusal, watcher conflict); on non-safety observation stops (`Unknown`, `Stuck`, `unreadable_selection`, clockless `GAME_KICKOFF_RECEIVE`), `step_advance.py` removes any stale `stop.json` and writes `handback.json` instead so the agent keeps control.

### 2.2 Step Boundaries & Primitives

Because Madden transitions span menu navigation, clockless cutscenes, single plays, and full week sims, the step engine defines three explicit step granularities (`--boundary action|clock|play`, default `action` inside `step-do`, selectable at `step-start` or per `step-do`):

1. **`step-start`** — Initializes `run_dir/step_state.json`, runs all startup safety checks (`save_name_refusal`, `watcher_running()`), captures one baseline `look`, writes `handback.json`, and returns:
   `python3 -m tools.madden_pilot step-start --mode watch-game|sim-season|advance --save CAREER-TUNE-... [--to TARGET] [--run-dir DIR] [--boundary action|clock|play] [--hold-seconds S] [--ready-token TOK] [--managed] [--dry-run]`
2. **`step-do`** — Executes **one** guarded action against an existing active `run_dir` (`step_state.json`), settles, re-captures one frame, updates `step_state.json`, writes `handback.json` (or `result.json` on `finish`), and prints the summary JSON to stdout:
   `python3 -m tools.madden_pilot step-do --run-dir DIR --action <ACTION> [args...] [--dry-run]`
   Supported `<ACTION>` values:
   - `look` — capture current frame + OCR + clock/week extraction without sending any input.
   - `wait` (`--seconds 1..30`, `--until-change`) — poll at ~1 Hz up to `--seconds` until `screen`, `clock`, or non-ticker `time_words` changes (prevents premature `Stuck` on transient black/loading frames like `0023_UNKNOWN` or `GAME_KICKOFF_RECEIVE`).
   - `key` (`--key up|down|left|right|z|c|escape|backspace|pgup|pgdn`, optional `--hold 0.1..2.0`) — sends one guarded key through `StepGuard` (`forbidden_keys` and screen policy checked against `catalog.json` + session mode).
   - `confirm` (`--target LABEL`, `--allow-space` with `--on-words W...`) — presses Space/confirm **only** when `Pilot` verifies the highlight border on `LABEL` inside the screen's allow-list (or matches an explicit kickoff/final-snap `allow_space` word guard with max cap, preserving `watch-game`'s no-play-call safety invariant). `PLAY SEASON GAME` is allowed only when `state.allow_play_season_game` is true (`mode == "watch-game"`). `EXIT TO DESKTOP` and `NO` on quit modals remain hard-refused.
   - `goto` (`--target SCREEN`, `--max-steps 1..8`) — runs a bounded `Pilot.goto` burst; stops immediately on arrival, safety refusal, or any `UNKNOWN`/unreadable frame (converting `PilotStop(Stuck|Unknown)` into `handback.json` rather than crashing).
   - `sim-chunk` (`--kind week|supersim-quarter|supersim-cop|supersim-play|autosave-copy`) — runs **one logical advance unit** (one week's `FORCE ADVANCE` + `SIM AHEAD`, or one Supersim jump button + bounded settle wait, or one autosave copy), then unconditionally returns `handback.json` with updated `clock`/`week` so the agent inspects before choosing the next chunk (never 320 blind loop presses).
   - `write-ready` — writes `ready.json` with `--ready-token`, current `screen`, `clock`, and `--hold-seconds` window before agent observation/recording hold.
   - `finish` — cleanly exits (`_quit_game` or `_leave_franchise` + autosave copy if configured), writes `result.json`, marks `step_state.json` `status: "done"`, and stops further key actions on that session.
3. **`step-status`** — Read-only inspection returning the last `handback.json` / `step_state.json` without touching the PC.

### 2.3 Refactoring `watch-game`, `sim-season`, and `advance`

- **`StepRunner` (`step_advance.py`):** Implements the phase transitions for `watch-game` (`OPEN_GAME` -> `PREGAME` -> `KICKOFF` -> `IN_GAME` -> `TARGET_REACHED` -> `READY_HOLD` -> `QUIT`), `sim-season` (`LOAD` -> `ADVANCE_WEEK` -> `AUTOSAVE` -> `QUIT`), and `advance` (`LOAD` -> `SINGLE_STOP` -> `AUTOSAVE` -> `QUIT`) as pure next-step helpers (`suggest_next_step(state, obs)` + `step_once(runner, action_override=None)`).
- **CLI behavior (`jobs.py`, `__main__.py`):**
  - Passing `--step` (or calling `step-start` / `step-do`) executes one step boundary and writes `handback.json`.
  - When `--resume DIR` or `--run-dir DIR` is passed with `--step` on `watch-game` / `sim-season` / `advance`, it advances one recommended boundary toward `--to` and hands back (`handback.json`).
  - Batch compatibility (`--auto`, or controlled by §8 Decision D3): runs `StepRunner.step_once()` in a bounded loop until `status == "done"`; critically, if any step hits `Unknown`, `unreadable_selection`, or clock ambiguity after 1 wait retry, `--auto` **still stops with `handback.json` (exit code `2`)** rather than destroying progress, allowing an agent to resume the same `--run-dir` with `step-do`!

### 2.4 OCR & Catalog Fixes for Observed `halftime-v043` Failures

1. **Vertically stacked clock OCR (`screens.extract_clock` + `jobs.read_game_clock`):**
   Extend quarter+clock pairing (`jobs.py:276-330`) so after scanning horizontal matches, any `QUARTER` token (`1ST|2ND|3RD|4TH|OT`, above `row < 0.965`) also pairs with the nearest `MM:SS` token (`seconds <= 15*60`) whose horizontal centers overlap or align within `abs(cx_q - cx_t) <= 0.08 * width` and vertical gap `abs(cy_q - cy_t) <= 0.08 * height` (covers `7:42` stacked above `1ST` in `0002_UNKNOWN.png`). Return `source: "ocr_pair" | "ocr_vertical"`.
2. **Raw `time_words` in `handback.json` (`screens.extract_time_words`):**
   Always extract up to 12 non-ticker (`row < 0.965`) OCR words matching `\d{1,2}:\d{2}|:\d{2}|^(1ST|2ND|3RD|4TH|OT|HALF|FINAL|KICKOFF)$` so the calling agent sees `1ST` / `:06` + `screenshot` PNG even if OCR dropped `7:42`.
3. **Overlay-resilient `SUPERSIM_MENU` (`tools/madden_pilot/catalog.json`):**
   Replace strict `"all": ["JUMP FORWARD"]` (`catalog.json:285-287`) with lower-panel markers observed intact under `MU CHANNEL STARTUP PROBE` in `drive/steps/0004_UNKNOWN.json` (`"any": ["JUMP FORWARD", "SIM SETTINGS", "CHANGE SPEED"]` combined with `"all": ["CANCEL SIM"]` and `"none": ["JUMP TO NEXT QUARTER", "JUMP TO END OF QUARTER", "JUMP TO CHANGE OF POSSESSION"]` so `SUPERSIM_JUMP_FORWARD` never collides).

### 2.5 Preserved Safety Guards (`StepGuard`)

Re-validated on **every** `step-start` and `step-do` call (not just startup):
- Save-name rules (`save_name_refusal`): `CAREER-MUBASE` always refused; `watch-game` and `advance` accept `CAREER-TUNE-*` only; `sim-season` requires `CAREER-TUNE-*` unless `--managed` (`CAREER-MU*`). Any tile selected on `FRANCHISE_LIST` must match `step_state.json["save"]`.
- `watcher_running()` check before any action (same rules as `jobs.py`).
- `catalog.json` `never_select` / `forbidden_keys` enforced inside `StepGuard` + `Pilot`; `stopped` session refuses any key/confirm/goto/sim-chunk action.

---

## 3. Risks and unknowns

1. **Multi-step drift across Windows OCR frames:** Sending one key per CLI invocation adds ~0.4–1.0 s process/OCR latency between steps compared to an in-process loop, which could miss brief transient menus during live gameplay (`GAME_PLAY_CALL` play clock ticking down).
   - *Mitigation:* `step-do --action key` supports optional quick `wait` settle, and `sim-chunk` handles short synchronous button+settle sequences (e.g. `FORCE ADVANCE` -> `SIM AHEAD`, or Pause -> `SUPERSIM_MENU` -> jump) before handing back.
2. **Supersim speed while waiting:** On `SUPERSIM_MENU` or `SUPERSIM_JUMP_FORWARD`, Windows OCR only reads the live screen during sim playback. If `wait` polls too fast or too long without checking sim termination markers (`CANCEL SIM` disappearing / `PLAY CALL` returning), the agent gets noisy intermediates.
   - *Mitigation:* `sim-chunk` stops as soon as `CANCEL SIM` clears or timeout hits (default 20–30 s chunk, never 180 s blind block) and hands back with current screen + clock.
3. **`tools/mod_check/runner.py` ready-token handoff:** `PilotDriver` spawns `watch-game` as a background child and polls `ready.json` (`runner.py:1346-1351`). Changing `watch-game`'s default exit behavior without coordinating `--auto` (or updating `PilotDriver`) would break `mod_check`.
   - *Mitigation:* Keep `--auto` explicit for unattended batch callers in Unit 4 (`runner.py`, `season_loop.py`, `supersim_loop.py`) alongside `handback.json` failure surfacing.
4. **`MU CHANNEL STARTUP PROBE` covering `JUMP TO NEXT PLAY` OCR:** Even if `SUPERSIM_MENU` classifies cleanly, highlighting `JUMP TO NEXT PLAY` (`drive/steps/0004_UNKNOWN.png`) still OCRs garbled (`"JUMP TO NEWeeKType"`).
   - *Mitigation:* Under `StepGuard`, add/verify catalog aliases or highlight-box row validation rather than blind clicking; an agent inspecting `handback.json` + PNG can see the overlay and navigate cleanly.

### Spike first
None needed before building the offline step architecture and parser fixes (the real-PC failure frames are already captured in `data/pilot_runs/2026-11-13_halftime-v043/`). Before enabling live `watch-game --step` on the PC in production, run one smoke walk on `Madden PC` (under JR's PC claim) verifying `SUPERSIM_MENU` classification and stacked clock extraction against `HudFranchiseNative`.

---

## 4. Tests

All tests run offline against `ScriptedMadden` and synthetic OCR `Frame` payloads (zero Windows/PC calls):

1. **`tests/test_madden_pilot_step_advance.py` (Unit 1):**
   - `step-start` initializes `step_state.json` + `handback.json`, enforces `save_name_refusal` (`CAREER-MUBASE` refused, `CAREER-TUNE-*` accepted), and blocks when `watcher_running()` is true.
   - Multi-process simulation: reload `step_state.json` across 5 separate calls (`look`, `key`, `wait`, `confirm`, `finish`); verify `steps/0001_...`..`0005_...` increment monotonically without overwriting, and `last_known` / `loaded_franchise` hydrate `Pilot`.
   - `Unknown` / transient blank `0023_UNKNOWN` frame writes `handback.json` (never fatal `stop.json`), allowing subsequent `wait` to recover to `GAME_PLAY_CALL`.
   - `stopped` state (after safety block) refuses subsequent `key`/`confirm`/`goto`/`sim-chunk` calls while permitting `look` / `step-status`.
   - `never_select`, `EXIT TO DESKTOP`, and unauthorized `PLAY SEASON GAME` (when `mode == "advance"`) are hard-refused across process boundaries.
2. **`tests/test_madden_pilot_clock_ocr.py` (Unit 2):**
   - Stacked vertical clock fixture reproducing `drive/steps/0002_UNKNOWN.png` (`7:42` above `1ST`, plus dropped-digits variant where only `1ST` appears): `extract_clock` parses stacked `(1, 462)` when digits OCR, and `extract_time_words` returns `["1ST"]` above ticker cutoff `0.965` (rejecting bottom Broadcast Ticker times at `row >= 0.965`).
   - Exact OCR line fixture from `data/pilot_runs/2026-11-13_halftime-v043/drive/steps/0004_UNKNOWN.json` (`"JUMP TO NEWeeKType"`, `"JUMP FOMatch"`, `"SPEED: FAST"`, `"CANCEL SIM"`, `"CHANGE SPEED"`): `screens.classify` classifies as `SUPERSIM_MENU` (not `UNKNOWN`), while `SUPERSIM_JUMP_FORWARD` fixture still classifies as `SUPERSIM_JUMP_FORWARD`.
3. **`tests/test_madden_pilot_step_jobs.py` (Unit 3):**
   - CLI `step-start`, `step-do`, `step-status` `--dry-run` walks for `watch-game --to halftime`, `sim-season`, and `advance`.
   - `watch-game --step` hands back on `GAME_KICKOFF_RECEIVE` (clockless) instead of crashing as `Stuck`, then resumes with `wait` + `sim-chunk` to `Q2 0:15` and `finish`.
   - `_boot_handback` fields (`status`, `kind`, `reason`, `screen`, `last_known`, `screenshot`, `step`, `next`, `time`) are preserved cleanly in `handback.json`.
   - `--auto` completes full `--dry-run` `sim-season`, `advance`, and `watch-game` runs and exits `2` with `handback.json` if an unrecoverable `Unknown` persists past 1 wait retry.
4. **`tests/test_pilot_caller_compat.py` (Unit 4):**
   - `engines/tuning/season_loop.py`, `engines/tuning/supersim_loop.py`, and `tools/mod_check/runner.py` pass `--auto` (or step loop) cleanly under mocked subprocesses and surface `handback.json` diagnostics cleanly on exit code `2`.

---

## 5. Work breakdown

### Unit 1: `step-core` — Stateful step engine, `handback.json` writer & `Pilot` hydration
- **Owns:** `tools/madden_pilot/step_advance.py`, `tools/madden_pilot/navigate.py`, `tests/test_madden_pilot_step_advance.py`
- **Depends on:** none
- **Done when:**
  - `Pilot.__init__` accepts `initial_step=0`, `initial_last_known=None`, `initial_loaded_franchise=None` without changing existing single-process defaults.
  - `step_advance.py` implements `StepState`, `StepGuard`, `start_step_session`, `execute_step`, `session_status`, atomic `handback.json` + `step_state.json` persistence, bounded `wait`/`key`/`confirm`/`goto`/`sim-chunk`/`write-ready`/`finish` handlers, and translation of non-safety `PilotStop(Stuck|Unknown)` into `handback.json`.
  - All safety invariants (`save_name_refusal` callback hook, `watcher_running` hook, `never_select`, `forbidden_keys`, `stopped` lock, `PLAY SEASON GAME` mode gate) pass across reloads.
- **Verify:** `python3 -m unittest tests.test_madden_pilot_step_advance tests.test_madden_pilot_nav`

### Unit 2: `ocr-catalog` — Vertical scorebug clock parsing, `time_words` extraction & overlay-safe `SUPERSIM_MENU`
- **Owns:** `tools/madden_pilot/screens.py`, `tools/madden_pilot/catalog.json`, `tests/test_madden_pilot_clock_ocr.py`
- **Depends on:** none
- **Done when:**
  - `screens.py` exports `extract_time_words(frame, ticker_top=0.965)` and `extract_clock(frame, ticker_top=0.965)` supporting horizontal right-of-quarter and vertically stacked clock-above/below-quarter layout (`abs(cx_q - cx_t) <= 0.08 * w`, `abs(cy_q - cy_t) <= 0.08 * h`).
  - `catalog.json` classifies `SUPERSIM_MENU` when top-left `"JUMP FORWARD"` is obscured by overlays (matching intact `"CANCEL SIM"` + `"SPEED:"` / `"CHANGE SPEED"` / `"SIM SETTINGS"`, excluding `SUPERSIM_JUMP_FORWARD` phrases).
- **Verify:** `python3 -m unittest tests.test_madden_pilot_clock_ocr tests.test_madden_pilot_spike`

### Unit 3: `jobs-cli` — Wire `step-start`/`step-do`/`step-status` and `--step`/`--resume`/`--auto` into `jobs.py` & `__main__.py`
- **Owns:** `tools/madden_pilot/jobs.py`, `tools/madden_pilot/__main__.py`, `tests/test_madden_pilot_step_jobs.py`
- **Depends on:** Unit 1 (`step-core`), Unit 2 (`ocr-catalog`)
- **Done when:**
  - `jobs.read_game_clock` delegates to `screens.extract_clock` (preserving its `(quarter, clock, q_num, sec)` return contract).
  - `__main__.py` registers `step-start`, `step-do`, `step-status` commands plus `--step`, `--resume`, `--auto`, `--boundary` on `watch-game`, `sim-season`, `advance` (leaving `boot-game` and `catch-up` behavior untouched).
  - Exit-code contract implemented consistently (`0` done/ok, `2` handback/unknown waiting for agent, `1` refused/hard-stop — adjusted per §8 Decision D4).
  - `watch_game`, `sim_season`, and `advance` route through `StepRunner` so both stepped execution and bounded `--auto` share the exact same action primitives and `handback.json` fallback.
- **Verify:** `python3 -m unittest tests.test_madden_pilot_step_jobs tests.test_madden_pilot_jobs tests.test_madden_pilot_catch_up`

### Unit 4: `caller-compat` — Batch caller updates (`season_loop`, `supersim_loop`, `mod_check`)
- **Owns:** `engines/tuning/season_loop.py`, `engines/tuning/supersim_loop.py`, `tools/mod_check/runner.py`, `tests/test_pilot_caller_compat.py`
- **Depends on:** Unit 3 (`jobs-cli`)
- **Done when:**
  - `season_loop.py`, `supersim_loop.py`, and `mod_check/runner.py` invoke `sim-season` / `advance` / `watch-game` explicitly with `--auto` (or stepped loop if §8 prefers) and surface `handback.json` (`screen`, `reason`, `screenshot`) clearly when exit code `2` stops a batch run.
- **Verify:** `python3 -m pytest tests/test_pilot_caller_compat.py -q` (the file is pytest-style: `unittest` collects 0 tests from it and exits 5)

### Unit 5: `pilot-docs` — Update `/madden` skill & `MADDEN_PILOT.md` reference
- **Owns:** `docs/reference/MADDEN_PILOT.md`, `.claude/skills/madden/SKILL.md`
- **Depends on:** Unit 3 (`jobs-cli`)
- **Done when:**
  - Both docs document `step-start` / `step-do` / `step-status`, `--step` / `--resume` / `--auto`, the `handback.json` + `step_state.json` schema, and the safety rules enforced across steps.
- **Verify:** `python3 -m unittest tests.test_madden_pilot_step_jobs`

---

## 6. Waves

| Wave | Units | Parallel? |
|---|---|---|
| Wave 0 | Unit 1 (`step-core`), Unit 2 (`ocr-catalog`) | Yes (2 units) |
| Wave 1 | Unit 3 (`jobs-cli`) | Single unit |
| Wave 2 | Unit 4 (`caller-compat`), Unit 5 (`pilot-docs`) | Yes (2 units) |

### File ownership check

- `.claude/skills/madden/SKILL.md`: Unit 5
- `docs/reference/MADDEN_PILOT.md`: Unit 5
- `engines/tuning/season_loop.py`: Unit 4
- `engines/tuning/supersim_loop.py`: Unit 4
- `tests/test_madden_pilot_clock_ocr.py`: Unit 2
- `tests/test_madden_pilot_step_advance.py`: Unit 1
- `tests/test_madden_pilot_step_jobs.py`: Unit 3
- `tests/test_pilot_caller_compat.py`: Unit 4
- `tools/madden_pilot/__main__.py`: Unit 3
- `tools/madden_pilot/catalog.json`: Unit 2
- `tools/madden_pilot/jobs.py`: Unit 3
- `tools/madden_pilot/navigate.py`: Unit 1
- `tools/madden_pilot/screens.py`: Unit 2
- `tools/madden_pilot/step_advance.py`: Unit 1
- `tools/mod_check/runner.py`: Unit 4

*(Every owned path appears once. `PROJECT_SPEC.md`, `CLAUDE.md`, and `docs/not_started/PILOT_STEP_ADVANCE_PLAN.md` belong to no unit.)*

---

## 7. Spec changes when built

Update `PROJECT_SPEC.md` after merging Wave 1 & Wave 2:
- **Repository layout (`tools/madden_pilot/`):** Add `step_advance.py`, `tests/test_madden_pilot_step_advance.py`, `tests/test_madden_pilot_clock_ocr.py`, `tests/test_madden_pilot_step_jobs.py`, `tests/test_pilot_caller_compat.py`.
- **`data/pilot_runs/` (`PROJECT_SPEC.md:814`):** Note `step_state.json` and step-advance `handback.json` alongside `boot-game` `handback.json`.
- **Madden pilot section (`PROJECT_SPEC.md:866`):** Document `step-start` / `step-do` / `step-status`, `--step` / `--resume` / `--auto` modes on `sim-season` / `advance` / `watch-game`, cross-invocation `Pilot` state persistence & `StepGuard`, stacked vertical clock OCR + `time_words`, and overlay-safe `SUPERSIM_MENU` matching.

---

## 8. Decisions for JR

1. **What counts as a step boundary?** (explicit open question)
   - *Options:*
     - **A (`action` granularity by default, selectable `clock` or `play`):** Each `step-do` performs **one guarded action** (`look`, `wait`, `key`, `confirm`, short `goto`, or one `sim-chunk` such as one week advance or one Supersim jump/play press), then hands back immediately (`handback.json`). Calling agents can opt into `--boundary clock` (repeat bounded wait until scorebug clock/quarter changes) or `--boundary play` (one play call / kickoff / Supersim `JUMP TO NEXT PLAY` cycle) when driving in-game advances.
     - **B (Strict single UI key/wait only — `action` only, never `sim-chunk`):** Force every sub-action (menu down, Space, Confirm Sim Ahead, wait 15 s) to be a separate CLI round-trip. Higher safety on weird screens, slower during routine 18-week sims.
     - **C (Always wait for clock change / `play`):** Block until game clock moves or 30 s times out. Faster in quiet games, less responsive on static/loading screens like `SUPERSIM_MENU` or `GAME_KICKOFF_RECEIVE`.
   - **Recommendation:** **Option A** — `action` as the atomic default (so agents control stuck/overlay/clockless screens cleanly without hidden timeouts), with `--boundary play` / `sim-chunk` available for known multi-press transitions (`FORCE ADVANCE` + `SIM AHEAD`, or Supersim play jump + settle).

2. **What exact payload is handed back to the agent at each boundary?** (explicit open question)
   - *Options:*
     - **A (Extended `handback.json` matching `boot-game` + structured context + PNG path):** Keep every `boot-game` key (`status`, `kind`, `reason`, `screen`, `last_known`, `screenshot`, `step`, `next`, `time`) and add compact `clock`, `time_words` (raw non-ticker OCR time/quarter tokens), `week`, `ocr` (`lines`, `highlight`), `last_action`, and legal `next` command suggestions. Full OCR boxes stay in `steps/NNNN_<screen>.json`.
     - **B (Minimal `boot-game` shape only + `steps/NNNN.json` pointer):** Agent reads `steps/NNNN_<screen>.json` and parses OCR/clock itself. Fewer keys in `handback.json`, extra file reads per step.
     - **C (Also attach local vision description `ollama:qwen3.5:4b` like `spike-*`):** Adds ~2–4 s latency per step even when OCR is already clean.
   - **Recommendation:** **Option A** — extended `handback.json` (plus `screenshot` PNG path so an agent can inspect images directly when `clock` is `None` or `screen == "UNKNOWN"`), with **no** automatic local vision call per step (an agent can invoke vision or view `screenshot` only when OCR is ambiguous).

3. **Default behavior when running `sim-season`, `watch-game`, and `advance` directly without flags:**
   - *Options:*
     - **A (Stepped by default; `--auto` for batch callers):** Running `watch-game`, `sim-season`, or `advance` runs one step (or hands back at the first boundary / `handback.json`), while `season_loop.py`, `supersim_loop.py`, and `mod_check/runner.py` explicitly pass `--auto` (and `--auto` still yields `handback.json` if an unexpected screen/stall occurs).
     - **B (Keep `--auto` behavior as default on `sim-season`/`advance`/`watch-game`, add `--step` + new `step-start`/`step-do` verbs):** Zero CLI breaking change for existing scripts, though interactive runs must pass `--step` or call `step-start`/`step-do`.
   - **Recommendation:** **Option A** — matches JR's ask (*"replace the fixed sim-season/watch-game/advance script with short steps that hand back to the agent after each one"*), while keeping `season_loop.py`, `supersim_loop.py`, and `mod_check/runner.py` working cleanly via explicit `--auto`.

4. **CLI exit code on `step-do` / `--step` handback:**
   - *Options:*
     - **A (`boot-game` convention: `0` when session finishes/`result.json`, `2` whenever `handback.json` is written, `1` on safety refusal).** Calling scripts must expect exit `2` (`set +e`) when stepping.
     - **B (`step-do` exits `0` on clean expected handback, `2` only on `UNKNOWN`/unexpected stall, `1` on safety refusal; `watch-game --step` keeps exit `2` for `handback.json`).**
   - **Recommendation:** **Option A** — one consistent convention (`status == "handback"` -> exit `2`, `__main__.py:648-650`) across `boot-game`, `step-start`, `step-do`, and `--step`, matching existing `_run()` logic.

### JR's answers (2026-11-13)
Approved as written with recommendations (**D1 = A**, **D2 = A**, **D3 = A**, **D4 = A**).

---

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 `step-core` | 0 | `pilot-step-core` | `—` | merged | `727797f8` (`627df16e`) |
| U2 `ocr-catalog` | 0 | `pilot-ocr-catalog` | `/tmp/opencode/pilot-ocr-catalog` | merged | `f18c0e6b` |
| U3 `jobs-cli` | 1 | `—` (direct on `main`) | `—` | landed — Done-when bullet 4 (route through `StepRunner`) and D1's `--boundary` not delivered as written: `--auto` keeps the old scripted route and `--boundary` is recorded but not acted on (said in M-1301; audit I-1/I-3) | `a1674d52`, docs follow-up `381e7596` |
| U4 `caller-compat` | 2 | `—` (direct on `main`) | `—` | landed | `b7ba0be1`, follow-up `30ec684c` |
| U5 `pilot-docs` | 2 | `—` (direct on `main`) | `—` | landed | `8dec3439`, docs follow-up `381e7596` |
