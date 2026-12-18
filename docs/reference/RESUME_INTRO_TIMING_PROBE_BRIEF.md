# T1 probe brief — is `INGAME-RESUMEDATA` created before or after the network pre-game intro?

**Status:** READY WHEN THE PRESENTATION PACK IS HEALTHY (not run, 2026-12-18, session `save-write-spike-brief`, offline desk only). No PC, no Madden, no save, no pack change was made for this brief.

**The one question this brief asks — and the only one:** **Is `INGAME-RESUMEDATA` first created before the network intro plays, during it, or after it?** Poll the file's **creation** and **every write** with timestamps, **record the pre-game**, and correlate the two clocks. No other question (no T2 frozen-record relaunch, no gameplay, no commentary, no pack evaluation).

**Why the recording is the only clock:** a resume record carries **no phase, segment, broadcast or network identifier field**. Its header returns only `written`, `build`, `mode` (`pipeline/ingame_resume.py:127-137`; `MADDEN_MEMORY_HOOKS_RESEARCH.md` §5.4, lines 197-214; `mode` was `Ultimate Career`/`Exhibition` across the 13 local snapshots). `PRES` and `SCOR` carry presentation/scoring strings, not a phase marker, and neither is decoded by `summarize()`. So the record cannot say whether it was written during the intro, pregame or live play — **the screen recording is the clock**; the file poll gives the other clock, and the answer is their correlation with a recorded start time. Do not infer timing from the record contents.

---

## 1. Known state and prerequisite (health gate before the probe)

- **Build:** current Madden 27 on PC-1 is **3495249** (check `MmcHarness info`: `game_build = cache_build = 3495249`; do not assume it.)
- **Where network pre-game openings live:** the **`HudFranchiseNative`** research pack (`C:/Users/jrere/AppData/Local/MMC/manager_config.json` → `Games.Madden27.Packs.HudFranchiseNative`; applied tree `ModData/HudFranchiseNative/Data/mods.json`). The opening mods there are **disabled** and built for **old builds**:
  - `Mu_PrimetimeOpeningsResearch.fbmod` — build **3468304**; disabled
  - `Mu_HolidayBroadcastOpenings.fbmod` — build **3464873**; disabled
  - both pre-game probes in the pack — `Mu_Pregame_Away_ID_Probe.fbmod` and `Mu_Pregame_Movie_Timing_Probe.fbmod` (verify the exact entry names against `manager_config.json` at run time) — build **3464873**; disabled
  - against the current build **3495249**. (Previously verified: `MADDEN_MEMORY_HOOKS_RESEARCH.md` §5.5; `DYNAMIC_PRESENTATION_RESEARCH.md` r5; `DYNAMIC_PRESENTATION_HANDOFF.md` research-pack inventory; old builds are refused/broken since 3487906 per `OWNED_PRESENTATION_MOD_PLAN.md` S1–S2.)
- **Prerequisite before running:** rebuild the opening mod(s) under the **current slug** for **3495249** and **re-enable** them in `HudFranchiseNative` (or install the healthy owned `Mu_Presentation.fbmod` / another built-for-3495249 network-intro pack), verify the applied `ModData/<pack>/Data/mods.json` actually carries the enabled opening mod(s) and the pack fingerprint, and confirm in a pregame control that a network intro plays. Do not launch the old 3468304/3464873 opening mods — that would be guessing.
- **Vanilla fallback is allowed for this question:** the intro's identity does **not** change the timing question. If no network-intro pack is healthy, a **vanilla intro** (or the stock intro under `Mu Base`/a clean pack on 3495249) answers the before/after timing equally well — record `intro_kind: "vanilla"` and which intro played, and proceed. Do not wait for the network-intro rebuild solely to answer T1. If no intro of any kind plays in the pregame recording, record **NOT ANSWERED** rather than guessing.

---

## 2. Fixture and setup (no live/production saves)

1. **Claim the PC** (`CLAIM · Madden PC`), stop `pipeline.watch_save`, offline only, no paid API, no DB write. Record the PC state on arrival (what is on screen, loaded pack, whether Madden is running).
2. **Clone only:** make a fresh disposable `CAREER-TUNE-*` clone with letters-only name ≤ 20 chars (e.g. `CAREER-TUNE-INTRO`) via `python3 -m tools.madden_pilot clone-save --from CAREER-MU2026 --to CAREER-TUNE-INTRO`; never use `CAREER-MU*`/`CAREER-MUBASE` as the probe save. Record clone SHA-256 and back it up (`<run>/clone.before`).
3. Pick a fixture that reaches a **network pre-game opening** (TNF/SNF/MNF game; or any game if using the vanilla intro fallback) on the clone. If a night game is not on the current week, sim the clone forward only with the normal `advance` flow until a night game is the user's game — or use a known existing clone fixture; do not edit the schedule or production saves. Record the fixture (season/week, teams, scheduled time) and the expected network (from the schedule) or `vanilla`.
4. **Pack check:** read-only verify `manager_config.json` and the applied `ModData/<pack>/Data/mods.json` (and fingerprint) before launch. Back up `manager_config.json` and record its SHA. If using `HudFranchiseNative`, launch by name only; do not re-order/install packs during the probe. `boot-game --park-saves` is acceptable to leave one tile (`CAREER-TUNE-INTRO`); if used, the park block and restore are recorded and no other session starts a PC job while parked.
5. Create the run folder `<run> = data/pilot_runs/<stamp>_resume-intro-t1/`. Save logs, frames, clocks and JSON there.

---

## 3. The two clocks (start both before the pre-game appears)

**Clock A — `INGAME-RESUMEDATA` tight poll (creation + every write + removal):**

- Start a poller on the saves folder (or specifically `INGAME-RESUMEDATA`) **before** leaving the hub for the game, and keep it running past kickoff / the first snap and through the intro. Poll as tightly as practical (target **≤ 0.1–0.25 s**; `tools/save_write_logger.py` accepts `--interval` as a float but also does a process check every 5 s — a small dedicated read-only Python loop is better for tight timing). For each observed event log, in one line with both wall-clock UTC/local and `time.monotonic_ns()`:
  - event: `new` / `changed` / `removed` / `reappeared`
  - detected_at (epoch seconds + ISO UTC + monotonic_ns)
  - `st_mtime_ns`, size, and sha256 when readable (a mid-write read failure is logged, not fatal)
  - file header (`read_header`: `written`, `build`, `mode`) when parseable
- Record the file's state **before** entering the game (absent, or leftover from a previous game with its mtime/sha). If a leftover `INGAME-RESUMEDATA` exists before the pregame, record that fact and its removal/reappearance; the "first creation" for the new game is the first `new` after it was absent (or the first write after a recorded absence/removal). Do not delete it by hand.
- Also log `SUSPEND-RESUMEDATA` and Madden process start/exit timestamps for context (separate from the answer).
- Record the **local clock offset** between the WSL poller clock and the Windows recorder clock at start and end (or run the poller and recorder on the same wall-clock source if possible; record any offset and its uncertainty). Windows/WSL clock sync should be checked with a timestamped file pair before the run.

**Clock B — screen recording of the pre-game (the only phase clock):**

- Start the recorder **before** the pre-game screen can appear — i.e. before pressing `PLAY SEASON GAME` (or before the `GAME_PREGAME_PIVOT`/`GAME_PREGAME_READY` card appears), and keep it running **through the network intro and past kickoff / the first live snap** so the intro's first and last frames and kickoff are all in the recording.
- Use the driver's recorder: `tools/madden_pilot/capture.py` (`capture.capture(dir, seconds=..., fps=5, width=960)`; up to 600 s per capture, ~28 MB/min; or `win_agent record` with `--fps` up to 10, `--seconds` 1–600). Record the **exact start time** (epoch + ISO UTC + monotonic), the target directory, the args (`fps`, `width`, `seconds`), and the returned `frames`/`fps_actual`/`first`/`last`. Each frame's file mtime is evidence; compute frame wall-clock from the recorded start and cadence (and cross-check against frame mtimes, noting the offset).
- If using `watch-game`/`boot-game`, remember they may hold/press at a readiness point; the recorder must start before the game flow reaches the pregame. `boot-game --save CAREER-TUNE-INTRO --to pregame` stops on the readiness card and is a safe place to start the recorder; then proceed with the normal pilot presses (JR or pilot, per the run rules) to the pre-game.
- Take still screenshots of the pre-game card and the intro's first/last frames as anchors if the recorder is not running yet (the recording is required for correlation; stills are supplementary).

---

## 4. Run steps

1. Launch the verified pack (cold boot or by name as available). Do not change pack/config during the run.
2. Load the `CAREER-TUNE-INTRO` tile; confirm hub header matches the clone's save header (year/week) and record it. If wrong save loaded, stop.
3. Start Clock A poller (tight) and record initial file state; start Clock B recorder; record both start times.
4. Navigate to the fixture game and start it (GAMEDAY → `PLAY SEASON GAME` → pregame pivot/card → READY). Hold Space to kick only if the normal pregame flow requires the kickoff press; keep recording through kickoff and at least the first snap, and keep Clock A running through that point.
5. Let the game reach live play (or first snap) and stop Clock A and Clock B at recorded times. Then leave cleanly (pause → QUIT GAME → `YES - EXIT TO MENU` or normal quit to Franchise List per the pilot rules; record whether `<clone>-AUTOSAVE` was written).
6. Save: `<run>/file_events.jsonl` (Clock A), `<run>/recording/` frames + capture result JSON (Clock B), `<run>/clocks.json` (start/end/offset), `<run>/fixture.json`, `<run>/pack_check.json`, `<run>/header_samples.json` (`read_header` of each version of `INGAME-RESUMEDATA`, showing only `written`/`build`/`mode`). No hand edits to the record or save.

---

## 5. Correlation (what to compute and report)

Read the recording in two passes: a coarse contact sheet (or 1 fps frames) to find the **network intro window**, then fine frames around its start/end and kickoff. Define and record:

- `intro_start` = first frame of the network opening (identify the network intro on the frame itself — logos/graphics — never from the run metadata; for a vanilla intro, first frame of the stock opening).
- `intro_end` = last frame of the opening before the kickoff/READY transition (and `kickoff` = first kickoff/live-play frame if visible).
- `first_creation` = earliest `new` event (or first write after a recorded absence) for `INGAME-RESUMEDATA` in Clock A, with its detected_at, file mtime_ns, size, sha256, and `read_header` fields (`written`, `build`, `mode`).
- `every_write` = ordered list of all `changed`/`removed` events with timestamps and mtimes, so the report shows the full creation/write timeline, not just the first.
- Convert both clocks to one wall-clock axis using the recorded offset; report `delta_creation_minus_intro_start` and `delta_creation_minus_intro_end` with the poll interval and recorder frame interval as the timing bounds (do not claim precision finer than the clocks).

**Answer classification (pick one, plainly):**

| Verdict | Condition |
|---|---|
| **BEFORE_INTRO** | `first_creation` is before `intro_start` (with the clock uncertainty stated). |
| **DURING_INTRO** | `first_creation` falls between `intro_start` and `intro_end`. |
| **AFTER_INTRO** | `first_creation` is after `intro_end` (e.g. at/after kickoff). |
| **NOT_ANSWERED** | No intro visible in the recording, no `INGAME-RESUMEDATA` event captured, clocks unusable, or recording/poll failed. State why; do not infer. |

Also report, separately as observations (not the answer): first write after creation, any removal/recreation, header `mode`, `written`, `build`, and whether `INGAME-RESUMEDATA` existed at any time before the pregame started. Remember there is **no phase field** in the record — the verdict comes only from the recording-vs-poll correlation.

---

## 6. Stop conditions

- PC not claimed, `pipeline.watch_save` running, production save (`CAREER-MU*`/`CAREER-MUBASE`) named as the probe save, or a save other than the disposable clone would be loaded/written.
- No healthy intro pack and no vanilla/stock intro plays in the pre-game (record NOT_ANSWERED; do not try to force a pack while running).
- Pack is not built for 3495249 / applied `ModData` does not match the pack / old 3468304/3464873 opening mod is the only candidate.
- Wrong tile or hub header mismatch; fixture is not a game with the expected pregame; the pregame is skipped or the game jumps straight to kickoff with no intro visible.
- Recorder fails/returns no frames, the recording misses the intro start or kickoff, the poller fails, or clock offset cannot be bounded.
- Madden crash/hang/unknown screen that prevents a clean pre-game; any save corruption or unexpected write to a non-clone file.
- Any request to touch a production save/DB, install/reorder packs, or call a paid API.

## 7. Restore and reporting

1. Leave/quit the clone cleanly; record the final screen, whether `CAREER-TUNE-INTRO-AUTOSAVE` was written, and Madden/MMC state. Restore `manager_config.json` from its backup if it was changed (this probe changes no pack; verify SHA-256). Restore an unrestored save park if one was used (`restore-saves` / `boot-game`'s own finally). Delete or leave the disposable clone named (if deleted, ensure both `CAREER-TUNE-INTRO` and `-AUTOSAVE` are gone; keep the evidence recursively under `<run>/`).
2. Write `<run>/report.md` and a small `<run>/result.json` with: build, pack/fingerprint, applied manifest, intro kind (`network`/`vanilla`/`none`), fixture, clock bounds, `first_creation` + every write timestamp list, `intro_start`/`intro_end`/`kickoff` frame timestamps, the verdict table above, and the caveats (poll interval, frame cadence, clock offset). Cite frame files and event lines.
3. Release `CLAIM · Madden PC`, file claims, and any scratch DB (none needed) in a NOTICE; state the final PC state. If the verdict is NOT_ANSWERED, name exactly which prerequisite (pack health, intro visibility, clock) blocked it.
4. Do not make any production change from this probe. The result is evidence only; T2 (frozen earliest record relaunch) is a separate decision after this answer.
