# Pilot save-first `advance` (T-22)

**Status:** built — JR approved the deferred redesign on 2026-12-16 ("we do", M-5328); builder `pilot-save-first-advance` (deepseek-v4.1-flash), 2026-12-17 (landed on main; tests offline). Audit-c5 verdict M-5468 (PARTIAL) fixes F1–F6 landed 2026-12-17 by `fix-t22-savefirst` (deepseek-v4.1-flash): confirmed-tile in-place guard, live header authority (dry-run-only fallback), fresh stable judged bytes, TOCTOU copy verification, `_copy_autosave` advance-only scope, real WEEK 19-shape fixtures.
**Scope:** `tools/madden_pilot/jobs.py` (`advance`, `_load_franchise`, `_verify_loaded_save_first`, save-first decision helpers), `tools/madden_pilot/step_advance.py` (advance-mode load check, `_copy_autosave`), their tests, `docs/reference/MADDEN_PILOT.md`, `docs/reference/TRADEOFF_REGISTER.md` (T-22), `PROJECT_SPEC.md`.
**Non-goals:** `sim-season` and `boot-game` keep their existing `_verify_loaded` OCR cross-check and `sim-season`/`sim-chunk autosave-copy` keep the older copy-when-newer rule outside advance mode; `header_band.py` and `win_agent.py` are unchanged; no live Madden/PC/save/DB work.

## 1. Survey (why T-22)

- `jobs.advance` currently reads the stop **before** from the named save only when the hub is offseason/preseason; in season it prefers the hub's OCR header (`_proven_head(hub_head) or before_save`), reads the stop **after** from `_latest_save` and the hub (`_week_now`), then copies `<save>-AUTOSAVE` over the named save and only afterwards quits to the franchise list.
- `_load_franchise` and the in-place `_verify_named_franchise` call `_verify_loaded`, which stops a load whenever the hub's OCR header is unreadable, unproven or disagrees with the save. On the 4,105-frame header corpus that right-save stop class was **262 proved / 285 unproved** at `aa44b8a7` and **285 / 285** after the F3 band-disagreement fix (M-4450) — the OCR week is a decision input and every header shape fix either false-stops a right save or opens a wrong-accept path (M-4431/M-4436/M-4441).
- F4 (`_week_goes_backwards`) compared the two hub OCR reads, so a misread header (RPLY `week_07-3`: drawn 16 read 18, then 17) stopped an advance whose save pair (16 → 17) was right.
- `step_advance._copy_autosave` copies any newer autosave over the named save without reading either header; `_after_load_refusal` runs the OCR `_verify_loaded` for advance mode too.

## 2. Authoritative-file rule

1. **Before the press** the named save `<save>` is the only authority for the `from` stop: its own header (`jobs._save_header(save_path)`). The `<save>-AUTOSAVE` and the hub OCR header are never the `from` stop. On a **live** run a named save that exists but does not parse has no authoritative from-stop and stops `Stuck` (`before_unreadable`) **before any press** (audit-c5 F2, M-5468). The hub-header fallback (`stop_source: "hub_ocr_fallback"`) is kept for a **dry-run** fake with no save header only. An in-place `--franchise` advance also requires a confirmed tile record (`pilot.loaded_franchise`); with no record it refuses before the press (`Stuck`, `safety=True`: `no confirmed tile for <tile>; load it with advance --save (no --franchise) or boot-game`) rather than pressing a week on whatever league is open (audit-c5 F1).
2. **Press** the advance (`_sim_one_week` / `_simulate_draft`) exactly as before — same hub guard, same never-press-blind catalog route, same `_sim_one_week` Back-recovery guard.
3. **Quit** to `FRANCHISE_LIST` (`pilot.goto("FRANCHISE_LIST")`: QUIT_CONFIRM → YES, never EXIT_MADDEN, quit guard unchanged) so Madden flushes its autosave; `quit=False` keeps the in-place run on the hub and reads the autosave the sim wrote.
4. **Read** the autosave's own header (`_save_header(auto_path)`) as the only authority for the `to` stop. The hub header is captured once after the sim as `hub_read` evidence only; it is never a decision input and never causes a stop.
5. **Decide, then copy.** The autosave wins only when all hold:
   - the named save's file stamp **and sha256** did not move during the advance (nothing else rewrote it; catches a same-size same-mtime rewrite);
   - the autosave's header parses, is not the `from` stop, and the autosave **was written during this advance** (its file stamp/sha changed from before the press; a leftover file one stop ahead is refused as `autosave_not_written`, audit-c5 F3) — an unchanged, missing or unreadable autosave is re-read over `SAVE_SETTLE_LOOKS × SAVE_SETTLE_POLL` first (F4b: an unreadable file mid-write is settled too);
   - the autosave is newer than the named save when both files exist (a stale autosave is never authoritative);
   - its stop is the **immediate expected next stop** of the `from` stop (`_is_expected_next_stop`, same-season or the week-18 → next-season week-1 edge, offseason `STOP_ORDER`), never backwards (`_week_goes_backwards` on the save headers) and never a jump.
   - the bytes judged are the bytes copied (F4a): after the settle the autosave is hashed and its header re-read (a change while judging stops `Stuck`); `replace_with_copy(..., expected_sha=…)` verifies the temp file's sha before `os.replace` and a changed autosave raises `SaveCopyChanged` (temp removed, named save untouched); after the replace the named save's header is re-read and must hold the judged `to` stop.
   Only then is `replace_with_copy(auto_path, save_path, expected_sha=…)` called; `result.json` records `from`/`to` from the save headers, `stop_source: "save_first"`, `hub_read` and `settle_looks`.
6. **On any failed condition** the advance stops `Stuck` and **leaves the named save at its `from` stop untouched** (no copy); the autosave stays on disk for inspection. Every guard before the press (save-name policy, watcher, folder, `--year`, sha guard, preflight, park, draft/offseason rules, quit guard) is unchanged.
7. **Load check in advance:** `_verify_loaded_save_first` keeps the tile-identity check (`_verify_loaded_tile`, `_franchise_verification` still reports `franchise_verified`/`franchise_missing`) and reads the hub header as evidence, but the hub OCR header never stops an advance. The save-first before/after decision is the proof. `sim-season`/`boot-game` keep `_verify_loaded`.
8. **Stepped engine:** advance-mode `_after_load_refusal` uses `_verify_loaded_save_first`; `sim-season` keeps `_verify_loaded`. `_copy_autosave(save, folder, mode)` applies the save-first rule (`one_stop=False`: parse both headers, strictly forward and newer; unreadable/unchanged/backwards/stale refused with a `why`) **only when `mode == "advance"`**; `sim-season` and `sim-chunk autosave-copy` in the other modes keep the older copy-when-newer rule (audit-c5 F5).

## 3. Behaviour changes (documented)

- `advance` quits **before** it reads the autosave, decides and copies (was: read, copy, then quit). `to_screen` is the post-sim landing screen before the quit.
- In season the `from`/`to` stops in `result.json` are the named save's and the autosave's own headers, not the hub OCR header. A hub misread can no longer poison the receipt or trigger F4; a save-level backwards pair still stops.
- The hub OCR header no longer stops an `advance` load (right-save 262/285-stop class removed on the advance path; regression fixtures in `tests/fixtures/pilot_lv/`: `hub_week_band_disagree_0016`, `hub_fade_2028_week_16_0016`, `hub_week_2digit_13/15/16`, `hub_week_spaced_2digit_0018`, `hub_week_yearless_0043_week3`).
- A refused advance no longer copies first: unchanged, jumped, backwards, unreadable or stale autosaves leave the named save at the `from` stop (the M-3523 jump already did; the unchanged/backwards cases now do too).
- An in-place `--franchise` advance **requires a confirmed tile record**; without one it refuses before any press (audit-c5 F1). With the record present the load check stays save-first and the 262/285 fixtures advance `ok`.
- A **live** unreadable named save header stops `Stuck` before the press and an unreadable existing autosave stops `after_unreadable`; the hub-OCR fallback is dry-run only (audit-c5 F2).
- A leftover autosave that this advance did not write is refused (`autosave_not_written`); the named save's sha256 catches a same-mtime rewrite; the judged autosave bytes are verified at the copy and the copied named save is re-read (audit-c5 F3/F4).
- `step_advance._copy_autosave` applies the save-first rule **only in advance mode**; `sim-season` and non-advance `sim-chunk autosave-copy` keep the older copy-when-newer rule (audit-c5 F5).

## 4. Tests

- Pure decision tests for `_save_first_verdict` (ok / unchanged / backwards / jump / stale / named-changed / unreadable / autosave-not-written / hub-moved wording / stepped forward-vs-not-forward).
- Advance tests: save headers decide; quit-before-copy order; late autosave during the settle; unchanged/missing/jump/backwards/stale/named-changed autosave stops with the named save untouched; hub OCR wrong or unreadable cannot make an advance ok or stop one; save-first load verification on the 262/285-class fixtures (both in-place and load path); wrong-franchise tile check still stops.
- Audit-c5 M-5468 regression tests (test_madden_pilot_jobs.py): F1 no-tile in-place refusal + matching-tile counter on a 262/285 fixture; F2 live unreadable named/autosave header stops without press/copy; F3 leftover autosave `autosave_not_written` + same-mtime named rewrite caught by sha; F4a judged-bytes race and post-copy re-read; F4b mid-write unreadable autosave settled; F6 real-shaped `_save_header` headers at every season boundary (`WEEK 19/20/21/23`, Preseason, Offseason) and the `_next_stop` test helper is WEEK-shaped.
- Stepped tests: advance-mode load is save-first (OCR mismatch does not stop; `sim-season` still stops), `_copy_autosave` forward/refused cases in advance mode, `sim-season`/no-mode copy-when-newer preserved (audit-c5 F5), updated dummy-file tests with header stubs.
- All offline, synthetic fixtures/fakes only; no PC, Madden, save or DB.

## 5. Spec/docs updates

`docs/reference/MADDEN_PILOT.md` (`advance` row, `step_advance`/`_copy_autosave` notes), `docs/reference/TRADEOFF_REGISTER.md` T-22 status, `PROJECT_SPEC.md` (jobs.py row, step_advance.py row, stepped-sessions paragraph) via `tools.commit_paths`.
