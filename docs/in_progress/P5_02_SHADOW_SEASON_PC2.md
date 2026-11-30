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
| stops advanced and ingested | **22** stops, **23** ingests: week 26 was ingested twice, because the week's free-agency **wave 1 and wave 2 are two real stops on one tick** (`league_office_runs` 22 and 23; audit-cp M-3029 MED-2). `advance` `status: ok`, `quit: true`, 37.8 sim minutes across the season |
| pilot advances attempted | 36 on the day (the rest were the failures described in §5, all pre-loop-patch) |
| `persona_relationship_events` | **0 → 135,168**, all `season 2026`, all on universe `mu:1abd9a36…` |
| distinct facets | **9,473** |
| distinct persons with events | **2,325** of 3,236 `persona_core_profiles` (72%) — **all players**: no coach profile existed in the database, so every subject is a player |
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

**By producer rule** — the full table, not the first seven rows (audit-cp M-3029):

| rule | events |
|---|---|
| `tenure_window@producers-v2` | 48,444 |
| `resign_recognition@producers-v2` | 42,355 |
| `role_window@producers-v2` | 41,643 |
| `departure_expiry@producers-v2` | 818 |
| `injury@producers-v2` | 196 |
| `injury_resolved@producers-v2` | 168 |
| `release_dismissal@producers-v2` | 13 |
| `arrival_sign@producers-v2` | 13 |
| `arrival_trade@producers-v2` | 6 |
| `departure_trade@producers-v2` | 6 |
| `arrival_release@producers-v2` | 2 |
| *(none — the 1,491 `correction` rows)* | 1,491 |

**The 42,355 recognitions are a producer false positive, not re-signings** (audit-cp HIGH): each ingest re-scans
the contract table, supersedes the ACTIVE row and inserts a fresh one, and the rule counted every new ACTIVE row
with a same-team SUPERSEDED predecessor as a re-sign. 42,157 of the 42,355 (99.5%) have identical team, length,
total value, bonus and signed season/week to the contract they "replaced"; only 198 differ. The ledger's headline
counts stand as measured, but this row of them is an artifact, and it is fixed in code (§4a).

**By visibility:** `public` 93,525 · `private` 41,643 (every `role_window`). That is the **producer's own rule**,
not a shadow-mode one: role changes are private in every mode (`rules.py:406,429`), so shadow mode would have
hidden them even in active use.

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

The per-stop shape is **not** "one per live person plus the events they accumulate" (audit-cp, M-3029): about
2,040 of each ~6.7k stop were `resign_recognition` re-scan artifacts (42,157 of 42,355), so the real per-stop
population is nearer 4.6k once they are excluded — which is what the code now does (§4a). The short stops are the
partial ones (`tick 5` starts mid-week; 22 and 24–25 are the bye/playoff/offseason boundaries where the franchise
is between populations), and `tick 26` is doubled because both free-agency waves were ingested on it.

## 4. What this says about P5-02's question

P5-02 asks whether the producers and relationship ledgers are **complete** over a season. On this run:

- **Every stop produced events.** No stop came back empty, so nothing silently dropped a week. The per-stop
  counts are flat within 1% for ticks 6–21 and 23 only (22, 24, 25 and 26 are the boundary stops above).
- **No envelope was rejected as `universe_unregistered`** — the whole 135,168 rows resolve to the
  registered universe, which is exactly the defect the 2026-11-13 run hit (4,639 of 4,639 **held**, per
  `TUNING_LEAGUE.md` §56/§158 — the run reported them as "rejected", which is the wrong word for a hold).
- **No duplicate `source_event_id`, but that does not make a replay safe.** The ids are contract-keyed
  (`mu:contract:<id>`), so a re-scan gives a **new** id for the same contract and `source_event_id` stays distinct
  while the ledger gains rows. Week 26 proves it: its second ingest retracted 1,491 recognitions as
  `event_vanished` corrections and re-emitted 1,491 new ones, so 2,982 of the 135,168 rows exist only because one
  tick was processed twice. A replay is safe per **stop** (`stop` is now part of the run key), not per tick.
- **2,325 of 3,236 profiles** produced at least one event; the remainder is people who never held a
  role, tenure or treatment window in this season. **Every one of those profiles is a player**, so this is 72% of
  the players and 0% of the coaches — and the per-stop count it used to be read against includes the re-scan
  artifacts above, so it is not "the live population" either.
- **29 pending events is not a drained ledger.** The queue only grew (13 → 28 → 29) and never drained: every row
  is a `hot_seat_kept@producers-v2` situation for a `db-coach`/`db-coordinator` alias, held `subject_unresolved`
  because no coach had a lifecycle profile (audit-cp MED-1). The producers' coach half — fired, promoted, hired,
  job pressure — therefore reached the ledger **not at all**, and this run says nothing about it (§4a fixes the
  intake, but the coach half is still unmeasured until a run carries it).

What it does **not** say:

- **Nothing is scored against a P5-02 gate** (there is no threshold file for it), and `producers`/`relationships`
  were the only two features on, so this is the first two steps of the D2 go-live order, not the whole switchboard.
- **The coach and coordinator half of the producers is unmeasured.** No coach fact landed (MED-1); the 29 pending
  rows are the whole of that coverage and none of them drained.
- **The recognition count is not a re-sign count** (HIGH): 99.5% of it is contract re-scan noise, fixed after the
  run, so a scored rerun's totals will be lower by about 42k rows.
- **A stop's events are not necessarily attributable to one ingest.** Week 26 was ingested twice (MED-2); its
  second batch both retracted and re-emitted, so rows from that tick are the sum of two stops.
- **Two `news_feed` rows were written**, not zero: the NFLPA Report Cards and the Compensatory Picks League Office
  offseason listings. They are not relationship-driven, but "no articles" is too strong.
- **Nothing about PC-2's own receipts is verified from here.** The advance receipts, the clone-save lineage, the
  pack `mods.json`, the per-stop `watch_save` logs and PC-2's `git rev-parse HEAD` at run time all live on PC-2
  and were never copied to PC-1 (audit-cp, "Not verified (PC-2-local)").
- **One stop contradicts §2's "game closed".** `league_office_runs` id 1 (week 5) is `FAILED` — *"Madden27.exe is
  running and the franchise may be loaded"* — and was never re-run, so the first stop's producer run happened
  against a save the league office refused to write. The producer still ran for tick 5; its inputs are
  unconfirmed.

### 4a. What the audit changed in code (audit-cp M-3029)

Three fixes landed after the run, and the numbers above are the pre-fix ledger's:

- **HIGH — `resign_recognition` ignores an unchanged re-scan.** `sources.read_tick` now carries the contract's
  terms (season, length, total value, bonus, cap figures, no-trade flag, incentive) and skips a new ACTIVE row
  whose terms equal the SUPERSEDED row it replaced; `rules.recognition` refuses the same case for any other
  caller.
- **MED-1 — the reviewed coaches get their `db-coach`/`db-coordinator` aliases.** The producers' run calls
  `staff_registry.ensure_reviewed_coaches` inside its own savepoint (the staff counterpart of
  `lifecycle_store.bind_db_players`), so a tuning database whose staff never went through the lifecycle intake
  still resolves the coach half. It reports `counts.staff_intake`.
- **MED-2 — runs are keyed by stop, not just by tick.** `relationship_producer_runs.stop` (migration
  `2027_03_03_relationship_producer_runs_stop.sql`) separates the free-agency waves, so wave 2 keeps its own
  receipt and does not retract wave 1's events.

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
