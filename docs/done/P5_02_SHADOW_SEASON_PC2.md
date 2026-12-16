# P5-02 shadow season on PC-2 (2026-11-29)

> **Moved to `docs/done/` on 2026-12-16 (housekeeping, `orchestrator-19`):** PC-2 shadow-season run note, archived.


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
| save | `CAREER-TUNE-P2-P5SHD`, cloned from `CAREER-MU2026` (`c3cb82f7…`, recorded here but in no artifact) with `madden_pilot clone-save` (pruned) |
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
# 2. the watcher ingests that stop with the franchise closed (Madden left running on its franchise
#    list; LEAGUE_OFFICE_FRANCHISE_CLOSED=1 asserts it), no model calls, no articles, no freeze
MU_NO_LLM=1 LEAGUE_OFFICE_FRANCHISE_CLOSED=1 .venv/bin/python -m pipeline.watch_save \
    "…/CAREER-TUNE-P2-P5SHD" --once \
    --dsn "host=100.82.39.8 dbname=madden_tune_p5_shadow user=postgres password=postgres" \
    --no-articles --no-freeze
```

The season was run end to end this way: weeks 4 → 18, then the wildcard, divisional, championship and
Super Bowl stops, and on into the first offseason stages. It stopped at JR's word at the offseason
boundary (offseason stage 3, `FREE_AGENCY`).

## 3. Result

| | |
|---|---|
| stops advanced and ingested | **23 stops on 22 ticks, 23 ingests**: tick 26's free-agency **wave 1 and wave 2 are two real stops** on one tick (`league_office_runs` 22 and 23; audit-cp M-3029 MED-2), and tick 7's ingest came from the autosave copy (§5.2). `advance` `status: ok`, `quit: true`, 37.8 sim minutes across the season |
| pilot advances attempted | **37 run dirs** on the day — 36 with a receipt, `2026-11-29_132254_advance` crashed before writing one (`TypeError`); **22 ok**. The rest are the failures in §5, and 145034/145117/145153 were **mid-loop**, not pre-loop-patch |
| `persona_relationship_events` | **0 → 135,168**, all `season 2026`, all on universe `mu:1abd9a36…` |
| distinct facets | **9,473** |
| distinct persons with events | **2,325** of 3,236 `persona_core_profiles` (72%) — **all players**: no coach profile existed in the database, so every subject is a player |
| duplicate `source_event_id` | **0** |
| `relationship_pending_events` | 0 → **29** |
| ticks/stops covered | **5 … 26** — 22 consecutive ticks, no gap (23 stops: tick 26 has two) |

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

**The 42,355 recognitions are mostly a producer false positive, not re-signings** (audit-cp HIGH on M-3029,
re-measured on M-3046): each ingest re-scans the contract table, supersedes the ACTIVE row and inserts a fresh one,
and the rule counted every new ACTIVE row with a same-team SUPERSEDED predecessor as a re-sign. Measured with the
first fix's equality (contract season, length, total, bonus, the cut figures, no-trade flag, incentive) **40,941
were suppressed and 1,414 kept**. Of the 1,414 kept, **1,216 (all at tick 24, OFFSEASON_START) are the contract-year
rollover**: length, total and bonus are identical and only Madden's recomputed `cut_savings` (1,216), `cut_penalty`
(1,144) and decremented `years_remaining` moved. Once the cut figures and the scan `season` are out of the key
(§4b), all 1,216 are suppressed too — **~42.2k (42,157) suppressed, 198 kept** — and the 198 are genuine new deals
(e.g. player 905: 5y/$46.06M → 5y/$79.84M). The ledger's headline counts stand as measured, but this row of them
is an artifact, and it is fixed in code (§4a, §4b).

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
2,040 of each ~6.7k stop are `resign_recognition` re-scan artifacts (42,157 of 42,355 under the corrected key,
§4b), so the real per-stop population is nearer 4.6k once they are excluded — which is what the code now does
(§4a). The short stops are the partial ones (`tick 5` starts mid-week; 22 and 24–25 are the
bye/playoff/offseason boundaries where the franchise is between populations), and `tick 26` is doubled because
both free-agency waves were ingested on it.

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
  job pressure — therefore reached the ledger **not at all**, and this run says nothing about it. The automatic
  coach intake that would have fixed it is **removed** (§4b): JR ruled that persona creation stays separate from
  producer work, so the coach half stays unmeasured until the reviewed staff intake is run as an explicit setup
  step.

What it does **not** say:

- **Nothing is scored against a P5-02 gate** (there is no threshold file for it), and `producers`/`relationships`
  were the only two features on, so this is the first two steps of the D2 go-live order, not the whole switchboard.
- **The coach and coordinator half of the producers is unmeasured, and stays so.** No coach fact landed (MED-1);
  the 29 pending rows are the whole of that coverage and none of them drained. Coach persona creation is now
  explicitly outside `run_tick` (JR, 2026-11-29), so the reviewed staff intake must be run as a setup step before
  a rerun can measure that half.
- **The recognition count is not a re-sign count** (HIGH). The first equality suppressed 40,941 and kept 1,414;
  excluding the cut figures and the scan `season` removes the last 1,216 rollover rows, so a scored rerun's totals
  are lower by about 42.2k rows (42,157 of the 42,355) and keep the 198 real deals (§4b).
- **A stop's events are not necessarily attributable to one ingest.** Week 26 was ingested twice (MED-2); its
  second batch both retracted and re-emitted, so rows from that tick are the sum of two stops.
- **Two `news_feed` rows were written**, not zero: the NFLPA Report Cards and the Compensatory Picks League Office
  offseason listings. They are not relationship-driven, but "no articles" is too strong.
- **PC-2's own receipts were copied to PC-1 on 2026-11-29** (`data/pc2_artifacts/p502-artifacts/`, M-3083) and
  `audit-cp` verified the save lineage, the pack fingerprint, the ingest code and tick 26 against them
  (M-3104): the 21 sha changes each fall inside a WRITTEN league-office window, the 22 ok after-shas are all
  distinct, and the pack `a40386ff…` recomputes exactly. Still PC-2-local: PC-2's `git HEAD` at run start, the
  tick-5–7 ingest logs, and the step PNGs.
- **One stop contradicts §2's closed-franchise rule.** `league_office_runs` id 1 (week 5) is `FAILED` — *"Madden27.exe is
  running and the franchise may be loaded"* — and was never re-run, so the first stop's producer run happened
  against a save the league office refused to write. The producer still ran for tick 5; its inputs are
  unconfirmed.

### 4a. What the audit changed in code (audit-cp M-3029)

Three fixes landed after the run, and the numbers above are the pre-fix ledger's (the equality itself was
corrected again in §4b):

- **HIGH — `resign_recognition` ignores an unchanged re-scan.** `sources.read_tick` now compares the contract with
  the row it superseded and skips a new ACTIVE row whose terms are the same; `rules.recognition` refuses the same
  case for any other caller. §4b corrects which fields "the same" means.
- **MED-1 — the coach half no longer holds silently.** The producers' coach envelopes stay `subject_unresolved`
  until a coach has a `db-coach`/`db-coordinator` alias, so the reviewed staff intake must run as an explicit setup
  step. §4b changes how: the run does **not** create personas (JR, 2026-11-29).
- **MED-2 — runs are keyed by stop, not just by tick.** `relationship_producer_runs.stop` (migration
  `2027_03_03_relationship_producer_runs_stop.sql`) separates the free-agency waves, so wave 2 keeps its own
  receipt and does not retract wave 1's events.

### 4b. What the recheck changed in code (audit-cp M-3046)

Four fixes, all offline and red-first tested, plus two INFO follow-ups from the same report (audit-cp M-3062):

- **HIGH — the contract-year rollover is not a re-sign.** The first equality included the scan `season` and the cut
  figures (`cut_savings`, `cut_penalty`), which Madden recomputes at the rollover (tick 24) while it decrements
  `years_remaining`. On `madden_tune_p5_shadow` that left 1,414 kept recognitions, of which 1,216 were rollover
  rows. `sources.contract_terms` now keys on **team, length, total value, bonus, no-trade flag, incentive and
  `signed_season`/`signed_week`** (NULL on a plain scan), and `rules.recognition` compares exactly that dict: 0
  recognitions on a rollover, 1 on a real new deal. Measured: 40,941 suppressed before, ~42.2k (42,157) after, 198
  real kept.
- **MED-1 — persona creation is out of the producer run (JR, 2026-11-29).** `run_tick` no longer calls a staff
  intake: it creates no coach persona, lifecycle person or `persona_core_profiles` row, live or shadow, and writes
  no `counts.staff_intake`. Coach personas stay in the reviewed `personality_inventory` staff flow (preview →
  JR's review → `apply --review --expect-hash`, explicit `--dsn`). `personality/staff_registry.ensure_reviewed_coaches`
  survives as an explicit operator helper only — never called by the runners or the watcher — and reads its seats
  in its own savepoint.
- **MED-2 LOW-3 — readiness gates on the `stop` columns.** `sources.tables_ready` requires `stop` on **both**
  `relationship_producer_runs` and `relationship_roster_observations`, and
  `personality/features.REQUIREMENTS['producers']` now requires `2027_01_28_relationship_producers.sql`,
  `2027_03_03_relationship_producer_runs_stop.sql` and `2027_03_04_relationship_roster_observations_stop.sql`, so an
  unmigrated database raises `NotMigratedError` cleanly instead of failing on an undefined column (and
  `record_failure` with it). Shared databases still have neither `stop` column: the migrations are held until this
  recheck passes.
- **MED-2 LOW-4 — wave 2's baseline is wave 1, receipts and roster alike.** `sources.previous_run` filters and
  orders by `(season, tick, stop)`, so free agency wave 2 (tick 26, stop 2) uses wave 1's `player_contracts`
  watermark and prior events instead of tick 25. **The roster observation is now keyed by the same stop**
  (`2027_03_04_relationship_roster_observations_stop.sql`, PK `(league_id, season, tick, stop, player_id)`):
  `store.save_observations(..., stop=…)` writes each stop's own rows and `sources.previous_observation(..., stop=…)`
  filters and orders by `(season, tick, stop)`, mirroring `previous_run`. Wave 2 therefore diffs against wave 1's
  roster, not tick 25's, so a player signed to B in wave 1 and traded to C in wave 2 emits **B's departure and C's
  arrival**; with tick 25 as the baseline it read as an unexplained `None -> C` change, `move_events` dropped it as
  `cause_unknown`, and both moves were lost. Wave 2 no longer overwrites wave 1's observation rows.
- **INFO — a rising `years_remaining` is a new deal.** `signed_season`/`signed_week` are 0% filled on every
  database and nothing writes them, so a same-terms re-sign was invisible to `contract_terms` and suppressed.
  `rules.rising_years` treats a contract whose `years_remaining` grew over the row it superseded as a new deal
  (Madden only ever decrements it at the rollover), and `read_tick` keeps that recognition.
- **INFO — the feature report sums every stop.** `feature_readers_core.read_producers` kept only the newest run per
  tick, so wave 1's tick-26 counts dropped out of the totals. It keeps the newest row per `(tick, stop)` and sums
  them, while tick coverage stays per tick; without the `stop` column it falls back to one stop per tick.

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
   the runner: if the autosave is newer, copy it over before the stop. The week-6→7 stop `122948` is the
   case: its hand-back is `kind: Driver` (*"not the foreground window"*), **not** FORCE ADVANCE, and it
   happened after the autosave was written.
3. **The game can close between stops** (a crash: twice on 11-29, ~13:34 and ~14:51); an advance's
   `quit: true` only returns to the franchise list, so every ok advance's preflight records `running: true`
   and the ingest runs with the franchise unloaded, not the game closed (audit-cp M-3104 MED-1). The runner relaunches through the
   `\Mu Tune` task when `Madden27.exe` is gone, which also re-exercises the splash click.
4. **Madden minimizes whenever it loses focus**, so any other window takes the front and the pilot's
   next look fails with `not the foreground window after refocusing`. The runner restores and focuses
   before each stop; a person using the desktop during a run still breaks stops, and the retry is what
   makes that survivable.
5. **The tuning ingest is ~5–10 min per stop from PC-2** because the database is on PC-1: the ingest
   process shows ~25 s of CPU over 7 min while it round-trips. A PC-1 ingest would be ~1 min. This is
   the single biggest cost of running the track on the second box.
6. **`FORCE ADVANCE` had no route out.** One stop hand-backed with
   `waited 90s for the end of FORCE ADVANCE, still on ADVANCE_MENU` while the flyout stayed up;
   re-running `advance` from a clean hub worked. **Fixed 2026-11-30** (`builder-109`, M-3112/M-3116):
   the wait now spends one Back, reads the week on the hub it reached, retries the advance once if the
   week did not move and carries on if it did — see `MADDEN_FAILURES.md`'s `advance-flyout-stuck` row.
7. **`resume-game-prompt` default.** JR's ruling, 2026-11-29: a Mu run never loads into a game, so the
   default answer is **DELETE** (dynamic-presentation debugging excepted). Recorded in
   `MADDEN_FAILURES.md`; the catalog still refuses to press either label.

## 6. State left behind

- `madden_tune_p5_shadow` at **2026 week 23**, offseason stage **3** (`FREE_AGENCY`) in the save, `producers` and
  `relationships` still `shadow (p5-02-1)`; the database has since moved on with the 2027 run (M-3086), so this
  is the state this run left, not the live one.
- `CAREER-TUNE-P2-P5SHD` (sha256 `6335d5a1…`) and its autosave in PC-2's saves folder; the pack set is
  as §1.
- `madden_mu2026` untouched by this box; no PC-1 file written.
