# Pilot save-first `advance` (T-22)

**Status:** built — JR approved the deferred redesign on 2026-12-16 ("we do", M-5328); builder `pilot-save-first-advance` (deepseek-v4.1-flash), 2026-12-17 (landed on main; tests offline).
**Scope:** `tools/madden_pilot/jobs.py` (`advance`, `_load_franchise`, `_verify_loaded_save_first`, save-first decision helpers), `tools/madden_pilot/step_advance.py` (advance-mode load check, `_copy_autosave`), their tests, `docs/reference/MADDEN_PILOT.md`, `docs/reference/TRADEOFF_REGISTER.md` (T-22), `PROJECT_SPEC.md`.
**Non-goals:** `sim-season` and `boot-game` keep their existing `_verify_loaded` OCR cross-check; `header_band.py` and `win_agent.py` are unchanged; no live Madden/PC/save/DB work.

## 1. Survey (why T-22)

- `jobs.advance` currently reads the stop **before** from the named save only when the hub is offseason/preseason; in season it prefers the hub's OCR header (`_proven_head(hub_head) or before_save`), reads the stop **after** from `_latest_save` and the hub (`_week_now`), then copies `<save>-AUTOSAVE` over the named save and only afterwards quits to the franchise list.
- `_load_franchise` and the in-place `_verify_named_franchise` call `_verify_loaded`, which stops a load whenever the hub's OCR header is unreadable, unproven or disagrees with the save. On the 4,105-frame header corpus that right-save stop class was **262 proved / 285 unproved** at `aa44b8a7` and **285 / 285** after the F3 band-disagreement fix (M-4450) — the OCR week is a decision input and every header shape fix either false-stops a right save or opens a wrong-accept path (M-4431/M-4436/M-4441).
- F4 (`_week_goes_backwards`) compared the two hub OCR reads, so a misread header (RPLY `week_07-3`: drawn 16 read 18, then 17) stopped an advance whose save pair (16 → 17) was right.
- `step_advance._copy_autosave` copies any newer autosave over the named save without reading either header; `_after_load_refusal` runs the OCR `_verify_loaded` for advance mode too.

## 2. Authoritative-file rule

1. **Before the press** the named save `<save>` is the only authority for the `from` stop: its own header (`jobs._save_header(save_path)`). The `<save>-AUTOSAVE` and the hub OCR header are never the `from` stop. (A run with no readable save header at all — a dry-run/synthetic fake with no save file — keeps the hub-header fallback and records `stop_source: "hub_ocr_fallback"`.)
2. **Press** the advance (`_sim_one_week` / `_simulate_draft`) exactly as before — same hub guard, same never-press-blind catalog route, same `_sim_one_week` Back-recovery guard.
3. **Quit** to `FRANCHISE_LIST` (`pilot.goto("FRANCHISE_LIST")`: QUIT_CONFIRM → YES, never EXIT_MADDEN, quit guard unchanged) so Madden flushes its autosave; `quit=False` keeps the in-place run on the hub and reads the autosave the sim wrote.
4. **Read** the autosave's own header (`_save_header(auto_path)`) as the only authority for the `to` stop. The hub header is captured once after the sim as `hub_read` evidence only; it is never a decision input and never causes a stop.
5. **Decide, then copy.** The autosave wins only when all hold:
   - the named save's file stamp did not move during the advance (nothing else rewrote it);
   - the autosave's header parses and is not the `from` stop (an unchanged or missing autosave is re-read over `SAVE_SETTLE_LOOKS × SAVE_SETTLE_POLL` first);
   - the autosave is newer than the named save when both files exist (a stale autosave is never authoritative);
   - its stop is the **immediate expected next stop** of the `from` stop (`_is_expected_next_stop`, same-season or the week-18 → next-season week-1 edge, offseason `STOP_ORDER`), never backwards (`_week_goes_backwards` on the save headers) and never a jump.
   Only then is `replace_with_copy(auto_path, save_path)` called; `result.json` records `from`/`to` from the save headers, `stop_source: "save_first"`, `hub_read` and `settle_looks`.
6. **On any failed condition** the advance stops `Stuck` and **leaves the named save at its `from` stop untouched** (no copy); the autosave stays on disk for inspection. Every guard before the press (save-name policy, watcher, folder, `--year`, sha guard, preflight, park, draft/offseason rules, quit guard) is unchanged.
7. **Load check in advance:** `_verify_loaded_save_first` keeps the tile-identity check (`_verify_loaded_tile`, `_franchise_verification` still reports `franchise_verified`/`franchise_missing`) and reads the hub header as evidence, but the hub OCR header never stops an advance. The save-first before/after decision is the proof. `sim-season`/`boot-game` keep `_verify_loaded`.
8. **Stepped engine:** advance-mode `_after_load_refusal` uses `_verify_loaded_save_first`; `sim-season` keeps `_verify_loaded`. `_copy_autosave` applies the same rule with `one_stop=False` (the autosave must parse and be strictly forward of the named save's header, and newer; unreadable/unchanged/backwards/stale is refused with a `why`).

## 3. Behaviour changes (documented)

- `advance` quits **before** it reads the autosave, decides and copies (was: read, copy, then quit). `to_screen` is the post-sim landing screen before the quit.
- In season the `from`/`to` stops in `result.json` are the named save's and the autosave's own headers, not the hub OCR header. A hub misread can no longer poison the receipt or trigger F4; a save-level backwards pair still stops.
- The hub OCR header no longer stops an `advance` load (right-save 262/285-stop class removed on the advance path; regression fixtures in `tests/fixtures/pilot_lv/`: `hub_week_band_disagree_0016`, `hub_fade_2028_week_16_0016`, `hub_week_2digit_13/15/16`, `hub_week_spaced_2digit_0018`, `hub_week_yearless_0043_week3`).
- A refused advance no longer copies first: unchanged, jumped, backwards, unreadable or stale autosaves leave the named save at the `from` stop (the M-3523 jump already did; the unchanged/backwards cases now do too).
- `step_advance._copy_autosave` refuses an autosave whose header is unreadable, unchanged, backwards or not newer instead of copying any newer file.

## 4. Tests

- Pure decision tests for `_save_first_verdict` (ok / unchanged / backwards / jump / stale / named-changed / unreadable / hub-moved wording / stepped forward-vs-not-forward).
- Advance tests: save headers decide; quit-before-copy order; late autosave during the settle; unchanged/missing/jump/backwards/stale/named-changed autosave stops with the named save untouched; hub OCR wrong or unreadable cannot make an advance ok or stop one; save-first load verification on the 262/285-class fixtures (both in-place and load path); wrong-franchise tile check still stops.
- Stepped tests: advance-mode load is save-first (OCR mismatch does not stop; `sim-season` still stops), `_copy_autosave` forward/refused cases, updated dummy-file tests with header stubs.
- All offline, synthetic fixtures/fakes only; no PC, Madden, save or DB.

## 5. Spec/docs updates

`docs/reference/MADDEN_PILOT.md` (`advance` row, `step_advance`/`_copy_autosave` notes), `docs/reference/TRADEOFF_REGISTER.md` T-22 status, `PROJECT_SPEC.md` (jobs.py row, step_advance.py row, stepped-sessions paragraph) via `tools.commit_paths`.
