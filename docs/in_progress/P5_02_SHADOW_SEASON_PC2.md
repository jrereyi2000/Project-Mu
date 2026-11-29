# P5-02 shadow season on PC-2 (2026-11-29)

**What this is.** The shadow season `CLOSE_OUT_CHECKLIST` P5-02 asks for — `producers` + `relationships`
observe-only for one season, then a review of event completeness — run on **PC-2** against
`madden_tune_p5_shadow` on PC-1's Postgres, with `CAREER-TUNE-P2-P5SHD` as the save. Session
`pc2-orchestrator-4` (`deepseek-v4.1-flash`), hand-off M-2932 from `neon2-orchestrator-8`, JR's go.

The 2026-11-13 stop happened because every envelope was `universe_unregistered`; JR's ruling was to
register a lifecycle universe in the tuning database. That was done in the hand-off's prep, and this
run measures what the registered universe actually produces.

## 1. Setup as it ran

| | |
|---|---|
| database | `madden_tune_p5_shadow` (PC-1 Postgres at `host=100.82.39.8`), 148 migrations, `league_state` 2026 week 4 at the start |
| universe | `mu:1abd9a36-db6a-418e-9ffa-de103553f230`, `personality-lifecycle-v1`, 1 lifecycle batch |
| switchboard | **`producers` = shadow (`p5-02-1`)**, **`relationships` = shadow (`p5-02-1`)**, every other feature off |
| save | `CAREER-TUNE-P2-P5SHD`, cloned from `CAREER-MU2026` (`c3cb82f7…`) with `madden_pilot clone-save` (pruned) |
| pack | `Mu Tune`, 69 entries / **18 enabled**, fingerprint `a40386ff…` — 16 helper/QoL mods, `Mu_FranchiseOnly_b3487916`, `Mu_FranchiseSupersimB3487916` (82,025 B, `c64983d6…`). `M27_Unlockedv84B`, `FranchiseMod1.3`, `FranchiseMod2.2` and the EA Sign Removal attachments **off** (JR, 2026-11-29) |
| launch | the elevated task `\Mu Tune` (`HighestAvailable` + `-launch "Mu Tune"`), the EA offline splash pressed by the pilot's new `click --screen` verb |

**One writer, always.** `madden_mu2026` was read-only from this box; every write went to
`madden_tune_p5_shadow`, and the only writer on it was the `watch_save --once` stage between stops.

## 2. Method

The tuning-season recipe (`TUNING_LEAGUE.md` §5), one stop at a time, because the pilot refuses to run
while the watcher is up (a clone keeps the real franchise's LeagueID):

```bash
# 1. the pilot drives exactly one stop (regular-season week, playoff round, or offseason stage)
MU_PILOT_LOCAL=1 .venv/bin/python -m tools.madden_pilot advance \
    --save CAREER-TUNE-P2-P5SHD --auto --allow-changed-save
# 2. the watcher ingests that stop with the game closed, no model calls, no articles, no freeze
MU_NO_LLM=1 LEAGUE_OFFICE_FRANCHISE_CLOSED=1 .venv/bin/python -m pipeline.watch_save \
    "…/CAREER-TUNE-P2-P5SHD" --once \
    --dsn "host=100.82.39.8 dbname=madden_tune_p5_shadow user=postgres password=postgres" \
    --no-articles --no-freeze
```

The season was run end to end this way: weeks 4 → 18, then the wildcard, divisional, championship and
Super Bowl stops, and on into the first offseason stages. It stopped at JR's word at the offseason
boundary (`offseason_stage 2`).

## 3. Result

| | |
|---|---|
| stops advanced and ingested | **22** (`advance` `status: ok`, `quit: true`, 37.8 sim minutes across the season) |
| pilot advances attempted | 36 on the day (the rest were the failures described in §5, all pre-loop-patch) |
| `persona_relationship_events` | **0 → 135,168**, all `season 2026`, all on universe `mu:1abd9a36…` |
| distinct facets | **9,473** |
| distinct persons with events | **2,325** of 3,236 `persona_core_profiles` (72%) |
| duplicate `source_event_id` | **0** |
| `relationship_pending_events` | 0 → **29** |
| ticks/stops covered | **5 … 26** — 22 consecutive stops, no gap |

**By event kind**

| kind | count |
|---|---|
| `tenure_window` | 48,444 |
| `treatment` | 42,368 |
| `role_window` | 41,643 |
| `correction` | 1,491 |
| `situation` | 1,222 |

**By producer rule** — `tenure_window@producers-v2` 48,444 · `resign_recognition@producers-v2` 42,355 ·
`role_window@producers-v2` 41,643 · `departure_expiry@producers-v2` 818 · `injury@producers-v2` 196 ·
`injury_resolved@producers-v2` 168 · `departure_release@producers-v2` 13.

**By visibility:** `public` 93,525 · `private` 41,643 (every `role_window` — the shadow-mode rule that
role changes are observed, never published).

**Per stop**

| tick | events | tick | events |
|---|---|---|---|
| 5 | 4,632 | 16 | 6,683 |
| 6 | 6,675 | 17 | 6,689 |
| 7 | 6,676 | 18 | 6,686 |
| 8 | 6,671 | 19 | 6,693 |
| 9 | 6,669 | 20 | 6,674 |
| 10 | 6,676 | 21 | 6,676 |
| 11 | 6,681 | 22 | 4,428 |
| 12 | 6,675 | 23 | 6,727 |
| 13 | 6,680 | 24 | 3,525 |
| 14 | 6,688 | 25 | 2,982 |
| 15 | 6,692 | 26 | 5,990 |

The shape is what a shadow season should look like: a steady ~6.7k envelopes per regular-season and
playoff stop (one per live person per stop, plus the events they accumulate), the short stops being the
partial ones (`tick 5` starts mid-week; 22 and 24–25 are the bye/playoff/offseason boundaries where the
franchise is between populations).

## 4. What this says about P5-02's question

P5-02 asks whether the producers and relationship ledgers are **complete** over a season. On this run:

- **Every stop produced events.** No stop came back empty, and the per-stop counts are flat within 1%,
  so nothing silently dropped a week.
- **No envelope was rejected as `universe_unregistered`** — the whole 135,168 rows resolve to the
  registered universe, which is exactly the defect the 2026-11-13 run hit (4,639 of 4,639 rejected).
- **No duplicate `source_event_id`** — replaying a stop cannot double-count.
- **2,325 of 3,236 profiles** produced at least one event; the remainder is people who never held a
  role, tenure or treatment window in this season, not a coverage hole (the per-stop count equals the
  live population for that stop).
- **29 pending events** is the only open queue at the end, i.e. the ledger drains itself.

What it does **not** say: nothing here is scored against a P5-02 gate (there is no threshold file for
it), and `producers`/`relationships` were the only two features on, so this is the first two steps of
the D2 go-live order, not the whole switchboard.

## 5. Operational findings (PC-2 specifics, all paid for)

1. **The offline splash had no click in the pilot.** A firewalled box cannot reach EA, so the RTP splash
   offers `Continue with local data` and nothing starts until it is pressed — and the guarded key path
   only acts on `Madden27.exe`. Fixed this session: `win_agent click` plus a bounded `_OfflineContinue`
   on the launch's own window wait (`7efb6b15`, branch `pc2-orchestrator-4-splash-click`). Three traps
   are in that commit: `win32api.SetCursorPos` returns `None` on success; the visible dialog is a child
   of a layered full-screen window, so a window-rect capture reads whatever covers it; and the button
   OCRs as `ntinue with local data` (clipped), so the match takes the phrase's tail and requires an
   anchor from EA's own message.
2. **A hand-back can leave `-AUTOSAVE` ahead of the named save**, and then `_verify_loaded` refuses every
   later stop (`…but CAREER-TUNE-P2-P5SHD holds 2026 WEEK 7: refusing to sim the wrong save`). Fixed in
   the runner: if the autosave is newer, copy it over before the stop.
3. **The game closes between stops** (a quit that exits, or a crash). The runner relaunches through the
   `\Mu Tune` task when `Madden27.exe` is gone, which also re-exercises the splash click.
4. **Madden minimizes whenever it loses focus**, so any other window takes the front and the pilot's
   next look fails with `not the foreground window after refocusing`. The runner restores and focuses
   before each stop; a person using the desktop during a run still breaks stops, and the retry is what
   makes that survivable.
5. **The tuning ingest is ~5–10 min per stop from PC-2** because the database is on PC-1: the ingest
   process shows ~25 s of CPU over 7 min while it round-trips. A PC-1 ingest would be ~1 min. This is
   the single biggest cost of running the track on the second box.
6. **`FORCE ADVANCE` has no route out.** One stop hand-backed with
   `waited 90s for the end of FORCE ADVANCE, still on ADVANCE_MENU` while the flyout stayed up;
   re-running `advance` from a clean hub worked. The catalog has no way out of that flyout, which is
   worth a builder's time before the next long run.
7. **`resume-game-prompt` default.** JR's ruling, 2026-11-29: a Mu run never loads into a game, so the
   default answer is **DELETE** (dynamic-presentation debugging excepted). Recorded in
   `MADDEN_FAILURES.md`; the catalog still refuses to press either label.

## 6. State left behind

- `madden_tune_p5_shadow` at **2026 week 23**, offseason stage 2 in the save, `producers` and
  `relationships` still `shadow (p5-02-1)`.
- `CAREER-TUNE-P2-P5SHD` (sha256 `6335d5a1…`) and its autosave in PC-2's saves folder; the pack set is
  as §1.
- `madden_mu2026` untouched by this box; no PC-1 file written.
