# P4-08 — The §5.4 save checks on the modded saves

**Check:** `docs/CLOSE_OUT_CHECKLIST.md` P4-08 (V2 §7.3 item 3) — re-run the eight `docs/done/PC_MIGRATION_PLAN.md`
§5.4 save checks on the **modded** saves. The 2026-10-29 pass ran them on the throwaway, unmodded
`CAREER-WEEK1/2/3`; sim and roster mods change the numbers.
**Run 1:** 2026-11-30, `builder-112` (`deepseek-v4.1-flash`, OpenCode Go). **Run 2 (close-out):** 2026-12-02, `builder-h14` (`gemini-4-hydrogen-high`), after JR confirmed Item 3 in-game (`M-3373`). **Run 3 (close-out re-run on the saves now on PC-1):** 2026-12-16, `closeout-preflight` (`deepseek-v4.1-flash`, HANDOFF M-5099) — the modded saves present on PC-1 (`CAREER-TUNE-FATBASE`/`-FATTHRA`/`-FATTHRB`/`-FATMRBA`/`-FATMRBB`/`-FATCOMB` at the 2026 Wildcard Playoff and `CAREER-TUNE-FATWINDC` at 2028 OffSeason after two rollovers); §7 has the numbers and `CLOSE_OUT_CHECKLIST.md` **P7-02** is ticked ☑. Offline checks: every save is copied to a temp file and only the copy is opened; **no save, pack, `Mu Base`, `Mu Tune` or database was written, moved or re-saved, and the game was not launched by any builder.**
**Verdict: PASS — items 1–6 pass on the modded saves (`CAREER-TUNE-MBAS`/`-TURN`/`-FMBL`, `CAREER-SB22FIXED -> CAREER-TUNE-MBAS`, postseason `CAREER-TUNE-P5LOOP` + local 285-game Super Bowl snapshots `p5loop3`/`p2f`, and multi-season rollovers `CAREER-TUNE-P2F`/`-P2G`/`-P5LOOPD`), with Item 2 passing within a season and across Advance Week while PGID rollover recycling stays open as `M-3285`; `CLOSE_OUT_CHECKLIST.md` P4-08 is ticked ☑.** Item 7 (recompute OVR on load) rests on the 2026-10-30 in-game check on `CAREER-2026SB-MODIFIED` (`docs/done/PC_MIGRATION_ARCHIVE.md:204-208` / `PROGRESSION_PLAN.md:432`), was not re-tested on the modded `CAREER-TUNE-*` lineage, and is documented on that 2026-10-30 evidence without claiming a modded-lineage re-check or JR acceptance of one (`M-3396`/`M-3411`); item 8 is obsolete.
Item 5 holds across a **complete 18-week regular season and postseason** (`CAREER-TUNE-P5LOOP` through Divisional: all 282 games survive via `GameDefensiveStats` one-row spill tables; corroborated through Conference Championships in `p5loop3/snapshot_2027.json` [284/284] and through the **Super Bowl** in local git-ignored `data/tuning/seasons/p5loop3/snapshot.json` and `data/tuning/seasons/p2f/snapshot.json` [285/285]) and across **two full season rollovers** (`CAREER-TUNE-P5LOOPD` 2028 Week 17 / raw `SeasonWeek=16`). Item 6 passes both internally across multi-season rollovers (`31,422/31,422`) and on the **15-advance cross-save delta** (`CAREER-SB22FIXED -> CAREER-TUNE-MBAS`: `32,480/32,480` sums, `2,997/2,997` `*LONGEST*`, `975/975` half-sack folds, 0 mismatches).

## 1. Method

| Save | mtime (EST / UTC) | How read | What it is |
|---|---|---|---|
| `CAREER-TUNE-MBAS` | 2026-11-30 12:36 / 17:36Z | `pc_save_reader.mjs` + a scratch table inspector (§5) | The P4-07 verification save. **2026 regular season complete (272 games played), at the Wild Card stage** (`CurrentWeek` 18, `WildcardPlayoff`): season year 2026, franchise year 0, `Franchise.LeagueID` 1287775425, 5,662,392 bytes (`md5` `1ed9b1c9bee7d89564919f5ca1945a99`, unchanged after JR's 2026-12-02 check). |
| `CAREER-TUNE-MBAS-AUTOSAVE` | 2026-11-30 12:36 / 17:36Z (2026-12-02 01:02 EST after JR's load) | `md5sum` + inspector | **Byte-identical to `CAREER-TUNE-MBAS`** during Run 1 (`1ed9b1c9bee7d89564919f5ca1945a99`); updated to `a282946ab841f1762028e48fc1cbcd1c` when JR loaded `CAREER-TUNE-MBAS` on 2026-12-02 for the Item 3 in-game check. |
| `CAREER-SB22FIXED` | 2026-11-20 14:40 / 19:40Z | `pc_save_reader.mjs` + scratch inspector | The Week 4 (`CurrentWeek` 3, 48 regular games played, weeks 0–2) ancestor of `CAREER-TUNE-MBAS` (`LeagueID` 1287775425, `md5` `aeb07a10ae562fd20fd42f87e8ee488d`), used for the Item 6 15-advance cross-save delta. |
| `CAREER-TUNE-TURN` | 2026-11-30 11:16 / 16:16Z | same | The fumble probe's third repeat: a different week-18 run on the same base pack, same league id. Corroborates the full-season results. |
| `CAREER-TUNE-TURN-AUTOSAVE` | 2026-11-30 11:16 / 16:16Z | `md5sum` + inspector | **Byte-identical to `CAREER-TUNE-TURN`** (`6945740df7246994bc4fb45e5f7cdb6f`). |
| `CAREER-TUNE-FMBL` | 2026-11-30 10:44 / 15:44Z | same | A clone of the base save `CAREER-SB22FIXED` that was never simmed: CurrentWeek 3, and its 96 played games (48 preseason + 48 regular, weeks 0–2) are identical to SB22FIXED's and to the first 96 in MBAS and TURN. **No game in it was simmed under a tuning pack, so it is not a control for the modded sim**; it shows only the base's week-3 state. |
| `CAREER-TUNE-P5LOOP` | 2026-11-30 18:54 / 23:54Z | `pc_save_reader.mjs` + scratch inspector | Postseason modded save (`LeagueID` 1287775425, `Mu Base`): 2026 `ConferencePlayoff` (`CurrentWeek` 20, franchise year 0) with 272 regular-season + 6 Wild Card + 4 Divisional games played (282 total). Used for Item 5 & 6 postseason checks. |
| `CAREER-TUNE-P2F` / `-P2G` | 2026-11-10 | `pc_save_reader.mjs` + scratch inspector | Season-rollover modded saves (`LeagueID` 1287775425): 2027 `RegularSeason` Week 1 (`CurrentWeek` 0, franchise year 1), after full 2026 postseason + offseason (48 preseason games played). |
| `CAREER-TUNE-P5LOOPD` | 2026-12-01 12:51 / 17:51Z | `pc_save_reader.mjs` + scratch inspector | Multi-season modded save (`LeagueID` 1287775425, `Mu Base`, 2 full rollovers: 2026 → 2027 → 2028): 2028 `RegularSeason` Week 17 (`CurrentWeek` 16, franchise year 2), 240 regular-season games played in 2028 (plus 48 preseason). Clean 2026 & 2027 offseasons. |
| `CAREER-TUNE-P5LOOP3` | 2026-12-01 00:32 / 05:32Z | `pc_save_reader.mjs` + scratch inspector (plus local git-ignored `data/tuning/seasons/p5loop3/snapshot.json`, `snapshot_2027.json`, `snapshot_2028.json` and `p2f/snapshot.json`) | Interrupted multi-season run (`LeagueID` 1287775425): 2028 `RegularSeason` Week 3 (`CurrentWeek` 2, franchise year 2, 32 regular games played). Local `p5loop3/snapshot.json` and `p2f/snapshot.json` (285/285 games, through Super Bowl) and `snapshot_2027.json` (284/284, through Conference Championships) document full postseason retention; the 2028 `P5LOOP3` save documents an anomaly in 62 2027-draftee rows from that crashed run. |

Counts are **live (non-empty) records**, not allocated capacity. A `Game*Stats` name can be spread over more than
one physical table (Madden spills rows out of a full table — §2, item 5); those are counted where noted.
`PlayerStatRecord` is five real tables, one per `PlayerStatRecordScope`; its 1,585 rows are the sum of the five.

The unmodded figures in the right-hand columns are the 2026-10-29 results recorded in `PC_MIGRATION_PLAN.md` §5.4.

## 2. Results

### Item 1 — Opens: **PASS**

`madden-franchise` 4.4.1 opens all inspected saves (`CAREER-TUNE-MBAS`/`-TURN`/`-FMBL`, `CAREER-SB22FIXED`, postseason `CAREER-TUNE-P5LOOP`, and multi-season `CAREER-TUNE-P2F`/`-P2G`/`-P5LOOP3`/`-P5LOOPD`) with the bundled Madden 27 (schema 620) schema. Every §5.3 table is present. The only stderr line is the library's expected *"Schema doesn't exist for this table. Generating generic schema from table header..."* for `Highlight` — the same table the 2026-10-29 pass found had no schema entry. No read error.

| §5.3 table | MBAS (full season) | TURN (full season) | FMBL (week 3) | Unmodded 2026-10-29 | Change |
|---|---:|---:|---:|---|---|
| `SeasonGame` | **348** / 429 | 348 / 429 | 367 / 429 | 335 | **+13** (272 regular, 49 preseason, 27 playoff bracket rows) |
| `GameOffensiveStats` | **6,129** / 7,700 | 6,118 | 1,216 | present; capacity 7,700 | ~350/week, same as unmodded |
| `GameDefensiveStats` | **13,623** (13,500 main + **123 spilled one-row tables**) | 13,743 (13,500 + 243) | 2,206 (no spill) | present; capacity 13,500 | **main table 100 % full at 18 weeks** |
| `GameKickingStats` | 1,089 / 1,500 | 1,087 | 193 | present; 64/week | same |
| `GameOLineStats` | 4,744 / 6,120 | 4,756 | 802 | present; ~260/week | same |
| `GameOffensiveKPReturnStats` | 855 / 1,200 | 872 | 152 | present | same |
| `GameDefensiveKPReturnStats` | 55 / 550 | 41 | 9 | present | same |
| `ScoringSummary` | **162** / 620 | 180 / 620 | 148 / 620 | present; latest **two** regular weeks | **latest one week only** (see item 3) |
| `Highlight` | **0** / 512 | 0 / 512 | 0 / 512 | 0 of 3,200 | 0 (capacity pruned to 512 by `prune_capacity.mjs`) |
| `NewsCenterArticle` | **21** / 100 | 27 | 32 | 17 / 39 / 45 | −24 against the unmodded week-3 save; articles roll off |
| `Injury` | **0** / 350 | 0 | 0 | 8–10 | **−8…10**; see note |
| `PlayerStatRecord` | **1,585** (297 + 322×4) | 1,585 | 1,585 | present | unchanged at every week state |
| `HistoryEntry` | **62,303** / 62,430 | 62,424 / 62,430 | 62,131 | 24k → 51k | **+~11k** vs the unmodded week-3 save; TURN is 6 rows from full |
| `MorphHead` | 0 / 33 | 0 | 0 | 0 | unchanged |
| `Player` | **3,325** rows (3,238 exported) | 3,325 (3,238) | 3,325 (3,238) | 3,244 players | **−6 exported players** (see item 2) |

**`Injury` note.** The table itself is empty, but injuries are not missing: they live on `Player`
(`InjuryStatus` / `IsInjuredReserve`). MBAS has **83 injured players, 66 on IR**; FMBL has **35 injured, 28 on
IR**. The reader reads the `Player` fields (as it always did), so nothing is lost — but the §5.4 expectation of
8–10 `Injury` rows is no longer how this build records them. **Why the table is empty is unmeasured:** a build
difference is one explanation, but the mods were not toggled to test it (see §3, item 6).

### Item 2 — PGIDs stable: **PASS within a season and across Advance Week (rollover recycling open as M-3285)**

| Test | Result |
|---|---|
| Players exported by the reader, each save | **3,238** in MBAS, TURN and FMBL |
| Distinct PGIDs / duplicates | **3,238 / 0** in each |
| PGID set, MBAS vs TURN vs FMBL | **identical sets**, 0 only-in-either |
| `CAREER-TUNE-MBAS` vs `-AUTOSAVE`, `-TURN` vs `-AUTOSAVE` | **byte-identical files**, so trivially the same PGIDs and Player rows |
| Across week states | **identical PGID list (md5 `acd6b50dd3`) in all 47 non-autosave 2026-season saves of league 1287775425**, spanning week 0 to week 18 — the assigned three included (the two 2027-week-0 saves in the same league have their own, different player sets) |
| Raw `Player` table | 3,325 non-empty rows: Signed 2,051, FreeAgent 522, Draft 389, PracticeSquad 274, Deleted 86, None 2, Created 1. The reader exports 3,238 (it drops `Deleted` and one nameless row). |
| Roster churn without PGID churn | MBAS vs TURN (two different week-18 runs): 23 players on a different team, 17 with a different status, 2 with a different OVR — PGIDs unchanged. |

Against the unmodded pass: **3,244 players each save → 3,238 (−6)**. The property the check asks about (same
PGIDs, no duplicates) holds; the absolute count moved by 6. **The cause is unmeasured:** it is *consistent with* the
different roster-size mod the modded franchise was created with (`M27-Pre80Cut65SalaryCapADD40Pr3yVer1-1`) against
the unmodded test franchise, but the mods were not toggled to isolate it (see §3, item 6).

**Across an advance and across season rollovers:** `CAREER-TUNE-MBAS` is cloned from `CAREER-SB22FIXED`
(`data/tuning/runs/mu-base-verify/verify.py:25`). The reader on copies gives SB22FIXED (week index 3) and MBAS
(week index 18) the identical 3,238-PGID set, 0 duplicates, 0 only-in-either: one branch, 15 advances apart
(audit-cp, batch3 recheck of M-3258). The autosaves are byte-identical copies (prior to JR's 2026-12-02 load of MBAS), and FMBL is a never-simmed clone of the same base, so it is not an independent ancestor. **Across season rollovers, PGIDs are NOT stable (open issue `M-3285`, `docs/reference/TUNING_LEAGUE.md:374-396`):** Madden recycles departed players' `PresentationId`s after rollovers — comparing `data/tuning/seasons/p5loopd/seed_snapshot.json` (2026) with `CAREER-TUNE-P5LOOPD` (2028) shows **10 of 2,524 shared PGIDs belong to a different player** (e.g., `2402`: Abdullah → Armstrong; `2431`: Burton → Wilbon; also `2443`, `2546`, `2548`, `2560`, `2658`, `2691`, `2769`, and `2816`). Within each single save independently, live exported PGIDs stay 0-duplicate (`CAREER-TUNE-P5LOOP` 3,238/0, `CAREER-TUNE-P2F` 3,151/0, `CAREER-TUNE-P2G` 3,143/0, `CAREER-TUNE-P5LOOP3` 3,129/0, and `CAREER-TUNE-P5LOOPD` 3,291/0; `pc_save_reader.mjs` excludes `ContractStatus === 'Deleted'` rows).

### Item 3 — Simmed games filled: **PASS (offline + JR in-game confirmed 2026-12-02)**

| Check | MBAS | TURN | FMBL |
|---|---|---|---|
| Played games (`HomeWon`/`AwayWon`) | **320** = 48 preseason + 272 regular | 320 | 96 = 48 + 48 |
| Quarter scores sum to the final (incl. OT) | **320 / 320** | 320 / 320 | 96 / 96 |
| Scoring summaries present | **16 / 16** in regular Week 18 (`SeasonWeek=17`, 162 plays); 0 in raw weeks 0–16 and 0 in preseason | 16 / 16 Week 18 (`SeasonWeek=17`, 180) | 16 / 16 Week 3 (`SeasonWeek=2`, 148) |
| Team box score present for every played game | **320 / 320** | 320 / 320 | 96 / 96 |
| Team box vs summed player lines — passing attempts | **544 / 544** team-games | 544 / 544 | 96 / 96 |
| Team box vs summed player lines — passing TDs | **544 / 544** | 544 / 544 | 96 / 96 |
| Team box vs summed player lines — rushing attempts | **525 / 544** | 525 / 544 | 93 / 96 |
| Team box vs summed player lines — rushing yards | **526 / 544** | 526 / 544 | 93 / 96 |
| The unmodded pass's 64-team-game sample (two latest weeks) | 63 / 64 rushing, **64 / 64** passing | 63 / 64 | 61 / 64 (weeks 1–2) |

Notes:

- **Scoring summaries now survive only the latest regular week** (`SeasonWeek=17` / Week 18 here, `SeasonWeek=2` / Week 3 in the week-3 save; `DivisionalPlayoff` `SeasonWeek=19` in `CAREER-TUNE-P5LOOP`), not the latest two as the 2026-10-29 pass found. The loader already has to read every week for this reason; the difference is recorded so nobody assumes two weeks are available at the end of a season.
- The 19 rushing misses (3.5 % of 544 team-games) are all in one direction: **the team box has up to 3 more
  attempts** (row 142, the worst, reads 26 against the summed lines' 23) **and more yards than the summed player
  lines**, and passing is exact. The same three games also miss in the week-3 save (raw weeks 1–2), before the tuned
  pack was in play, so 3 of the 19 sit in games outside its sim and 16 inside it. The pattern is consistent with a
  rush the game credits to the team and not to a player (a kneel/aborted play) — **a hypothesis, unmeasured**: no
  per-player row exists for it in `GameOffensiveStats` or `GameOffensiveKPReturnStats`, and
  `UnpublishedGameStats` is empty. The reader keeps the team box and the player lines separate, so this is a
  one-play difference between the two views, not lost data. The unmodded pass
  reported 64/64 on its sample; the modded season's sample is 63/64 with this same pattern.
- **In-game comparison — PASS (JR, 2026-12-02 ~01:03 EST, relayed in `M-3373`, scope clarified in `M-3396`).** JR loaded `CAREER-TUNE-MBAS`, opened **2026 regular season Week 18, LAC 33 @ DEN 7** (`SeasonGame` row 317, 0-indexed `SeasonWeek = 17`, `IsSimmed` true, `GameStatus = AwayWon`), and confirmed in-game that the score, **all rushing and passing yards**, and **team stats** match the save (`CAREER-TUNE-MBAS` itself stayed untouched at `md5` `1ed9b1c9bee7d89564919f5ca1945a99`; Madden updated `-AUTOSAVE` on load). Save box-score rows for row 317 (individual attempts/completions/TD/INT values are from the save read-back, not separately enumerated in JR's `M-3396` confirmation):
  - team: LAC **80 rush yards / 32 attempts, 34 pass attempts, 3 pass TDs, 371 total yards**; DEN **79 / 17, 41 pass attempts, 0 pass TDs, 277 total yards**;
  - individual: **Justin Herbert 224 pass yards** (34 attempts, 24 completions, 3 TD, 0 INT); **Bo Nix 149 pass yards** (41 attempts, 19 completions, 0 TD, 4 INT); **Omarion Hampton 49 rush yards** (20 carries); **RJ Harvey 41 rush yards** (11 carries).
- **Postseason and multi-season box-score corroboration (2026-12-02, `builder-h14`):**
  - `CAREER-TUNE-P5LOOP` (2026 postseason: 6 Wild Card + 4 Divisional = 10 games, 20 team-games): quarter sums **10/10**, team boxes **10/10**, passing attempts & TDs **20/20**, rushing attempts & yards **19/20** (1 team-over-player miss: game row 5, `SeasonWeek=19` away, team 28 vs player sum 27).
  - `CAREER-TUNE-P5LOOPD` (2028 regular season through Week 16: 240 games, 480 team-games): quarter sums **240/240**, team boxes **240/240**, passing TDs **480/480**, passing attempts **479/480**, rushing attempts & yards **473/480** (7 team-over-player misses). **Missing-player-lines case in a clean save (`M-3384 F2b`):** `CAREER-TUNE-P5LOOPD` game row 175 (2028 Week 8, home team 17) records `33` passing attempts in the team box against Tre Boykin's `28` attempts, with no other `GameOffensiveStats` passer row present in the clean save.

### Item 4 — `Highlight` rows: **PASS**

**0 live rows** in all inspected saves (`MBAS`, `TURN`, `FMBL`, `P5LOOP`, `P2F`, `P2G`, `P5LOOP3`, `P5LOOPD`), of 512 capacity (`prune_capacity.mjs` reduced the clones' 3,200-row allocation to 512). Confirms the 2026-10-29 result: `Highlight` is not filled for CPU-simmed games. Whether it fills for a game JR plays is still unknown and is unchanged by this check.

### Item 5 — Retention: **PASS (regular season + postseason survive via spill; season rollovers verified)**

`CAREER-TUNE-MBAS` is a complete 2026 regular season (`SeasonWeek` 0–17, i.e., Weeks 1–18, 16 games a week). Rows per week, bucketed by each stat row's `SeasonGame` reference:

| week | Offensive | Defensive | Kicking | OLine | Off KP | Def KP | ScoringSummary |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 371 | 868 | 64 | 266 | 47 | 6 | 0 |
| 1 | 426 | 669 | 66 | 264 | 50 | 1 | 0 |
| 2 | 419 | 669 | 63 | 272 | 55 | 2 | 0 |
| 3 | 330 | 841 | 64 | 281 | 51 | 1 | 0 |
| 4 | 318 | 785 | 60 | 267 | 51 | 2 | 0 |
| 5 | 279 | 732 | 56 | 245 | 47 | 2 | 0 |
| 6 | 294 | 726 | 56 | 247 | 44 | 1 | 0 |
| 7 | 295 | 726 | 56 | 249 | 46 | 3 | 0 |
| 8 | 325 | 759 | 60 | 266 | 51 | 3 | 0 |
| 9 | 318 | 713 | 56 | 254 | 47 | 4 | 0 |
| 10 | 278 | 664 | 52 | 226 | 47 | 4 | 0 |
| 11 | 359 | 818 | 64 | 285 | 44 | 3 | 0 |
| 12 | 316 | 721 | 56 | 245 | 42 | 2 | 0 |
| 13 | 345 | 762 | 60 | 262 | 47 | 1 | 0 |
| 14 | 354 | 799 | 64 | 281 | 51 | 2 | 0 |
| 15 | 362 | 798 | 64 | 274 | 47 | 3 | 0 |
| 16 | 367 | 789 | 64 | 275 | 45 | 8 | 0 |
| 17 | 373 | 784 | 64 | 285 | 43 | 7 | 162 |
| **total** | **6,129 / 7,700** | **13,623 / 13,500** | **1,089 / 1,500** | **4,744 / 6,120** | **855 / 1,200** | **55 / 550** | **162 / 620** |

- **Oldest week present: `SeasonWeek` 0 (Week 1) — the season's first week** — in every `Game*Stats` table, and every week has a stat row for **all 16 games** (18/18 weeks complete; the low `GameDefensiveKPReturnStats` counts are games with no defensive return, not purged rows).
- **The defense table does not have room for the season it just played, so Madden spills excess rows into one-row tables.** The main `GameDefensiveStats` table is exactly full (13,500), and the newest week's excess has spilled into **123 separate one-row tables** (all `SeasonWeek=17` / Week 18): 13,623 defensive rows in total. TURN shows the same at 243 spilled rows (13,743) and `CAREER-TUNE-DSBX` at 202 (13,702); the week-3 save has none. The reader follows `Player.GameStats` through those tables and reads all 13,623, so no data is lost in the save or the snapshot.
- The unmodded pass projected ~19 weeks of defense at its observed ~700 rows a week. The modded season needed 757 rows a week (13,623/18) and hit the 13,500-row wall in Week 18 (`SeasonWeek=17`).
- **Postseason retention (`CAREER-TUNE-P5LOOP`, 2026 `ConferencePlayoff`, `SeasonWeek=20`, plus local snapshots through Super Bowl):** all **282 / 282** played non-preseason games (272 regular-season `SeasonWeek` 0–17 + **6 `WildcardPlayoff` (`SeasonWeek=18`: 136 Off, 327 Def, 24 Kick, 107 OLine, 19 OffKP, 1 DefKP)** + **4 `DivisionalPlayoff` (`SeasonWeek=19`: 82 Off, 218 Def, 16 Kick, 72 OLine, 14 OffKP, 0 DefKP)**) survive in every `Game*Stats` table without purging Week 1 (`SeasonWeek=0`). `GameDefensiveStats` spills **1,441** rows into **1,441 separate one-row tables** (`14,941` total live rows), while the other five tables stay inside their main-table capacities (`GameOffensiveStats` 6,501/7,700; `GameKickingStats` 1,128/1,500; `GameOLineStats` 4,900/6,120; `GameOffensiveKPReturnStats` 896/1,200; `GameDefensiveKPReturnStats` 45/550). `ScoringSummary` holds only the latest played week (`DivisionalPlayoff` `SeasonWeek=19`: 40 plays). Corroborated through Conference Championships in local git-ignored `data/tuning/seasons/p5loop3/snapshot_2027.json` (2027 `SuperBowl`, `SeasonWeek=22`: 284/284 games, `13,934` `GameDefensiveStats` rows) and **through the Super Bowl (all 285 / 285 played games: 272 regular + 6 WC + 4 Div + 2 Conf + 1 Super Bowl)** in local git-ignored `data/tuning/seasons/p5loop3/snapshot.json` and `data/tuning/seasons/p2f/snapshot.json`.
- **Season rollover (`CAREER-TUNE-P2F`/`-P2G` at 2027 Week 1 / raw `SeasonWeek=0`, `CAREER-TUNE-P5LOOP3` at 2028 Week 3 / raw `2`, `CAREER-TUNE-P5LOOPD` at 2028 Week 17 / raw `16`):**
  - Entering the next regular season (`P2F`/`P2G` at 2027 `SeasonWeek=0`), Madden **clears prior-season `Game*Stats` tables** (all six `Game*Stats` tables hold `0` live rows) while **preserving prior seasons' `Season*Stats` rows** (`SEAS_YEAR=0` in 2027 saves; `SEAS_YEAR=0, 1, 2` in both 2028 saves `P5LOOP3` and `P5LOOPD`).
  - After **two full season rollovers** (`2026 → 2027 → 2028` in `CAREER-TUNE-P5LOOPD`, 2028 Week 17 / raw `SeasonWeek=16`), all 16 played weeks of 2028 (`2:RegularSeason:0..15`, 240 games) survive cleanly inside main-table capacities (`GameDefensiveStats` 12,033/13,500, 0 spill; `GameOffensiveStats` 5,777/7,700; `GameKickingStats` 945/1,500; `GameOLineStats` 4,078/6,120; `GameOffensiveKPReturnStats` 767/1,200; `GameDefensiveKPReturnStats` 56/550).
  - **Quirk in `CAREER-TUNE-P5LOOPD` (harmless to loader):** 17 `SeasonYear=0` (2026) `SeasonGame` rows (all `TeamIndex 26` games across `SeasonWeek` 0–17) and 17 linked `Game*Stats` rows on FreeAgent `Alvin Kamara` (`pgid 12551`; 2 `GameOffensiveStats` + 15 `GameOffensiveKPReturnStats`) persisted across both rollovers; `pipeline/load_save.py:649` filters `g["franchise_year"] != year`, so stale prior-season rows are ignored.
- **`HistoryEntry` (not a per-game table):** sits in 2 tables (`1`-row + `62,430`-row main table) and stays bounded near 62k across seasons (`MBAS` 62,303/62,430, `TURN` 62,424/62,430, `P5LOOP` 62,397/62,430, `P2F` 59,709/62,430, `P2G` 60,705/62,430, `P5LOOP3` 62,247/62,430, `P5LOOPD` 62,156/62,430).

### Item 6 — Season rows match: **PASS (internal + cross-save delta + multi-season rollovers)**

1. **Cross-save week delta (`CAREER-SB22FIXED` Week 4 / raw `SeasonWeek=3` → `CAREER-TUNE-MBAS` WildcardPlayoff / raw `18`, 15 advances on one branch, `LeagueID` 1287775425):**
   - `3,238` exported players in each (`0` only-in-either).
   - Across all `1,987` current-year (`SEAS_YEAR = 0`) season rows (`31` players moved between base and `…KPReturn` tables between the two saves and were matched across the table union):
     - **Summed fields** (`Δ(MBAS.season - SB22FIXED.season)` vs sum of newly linked `SeasonWeek` 3–17 `Game*Stats` rows): **32,480 / 32,480** (`0` mismatches: `SeasonOffensiveStats` 8,880/8,880 [444], `SeasonOffensiveKPReturnStats` 2,834/2,834 [112], `SeasonDefensiveStats` 17,262/17,262 [959], `SeasonDefensiveKPReturnStats` 360/360 [16], `SeasonKickingStats` 1,584/1,584 [66], `SeasonOLineStats` 1,560/1,560 [390]).
     - **`*LONGEST*` fields** (`MBAS.season == max(SB22FIXED.season, max(new_games))`, including `DSECINTLONGESTRETURN`): **2,997 / 2,997** (`0` mismatches).
     - **Half-sack fold** (`ΔDLINESACKS == oldFull + newFull + ⌊(oldHalf + newHalf)/2⌋ - oldSeasonSacks`): **975 / 975** (`0` mismatches).

2. **Internal season-vs-game test on `MBAS`, `TURN`, `FMBL`, postseason `P5LOOP`, and multi-season `P5LOOPD`:**
   Every current-year season row was compared field-by-field with the sum (and running maximum for `*LONGEST*`) of the same player's linked per-game rows across the union of base and `…KPReturn` tables. (In Run 1 on `MBAS`, `DSECINTLONGESTRETURN` was counted as a summed field only because it had 0s; Run 2 checks all shared numeric fields including `DOWNSPLAYED` on OLine and treats all `*LONGEST*` substrings as maxima.)

| Season table | Season rows (current year) | Players compared | Summed fields matched | `*LONGEST` = max | Notes |
|---|---:|---:|---:|---:|---|
| `SeasonOffensiveStats` | 449 | 444 | **9,324 / 9,324** | 1,332 / 1,332 | 5 rows with no game rows skipped |
| `SeasonOffensiveKPReturnStats` | 117 | 112 | **3,024 / 3,024** | 560 / 560 | |
| `SeasonDefensiveStats` | 969 | 959 | **15,344 / 15,344** | 959 / 959 | half-sack fold handled: 959 / 959 |
| `SeasonDefensiveKPReturnStats` | 18 | 16 | **352 / 352** | 48 / 48 | half-sack fold 16 / 16 |
| `SeasonKickingStats` | 66 | 66 | **1,650 / 1,650** | 132 / 132 | |
| `SeasonOLineStats` | 390 (+274 prior-year) | 390 | **1,170 / 1,170** | — | 274 rows with `SEAS_YEAR` = −1 (prior-year history) skipped, as §5.4 says |
| **MBAS total** | **2,009** | **1,987** | **30,864 / 30,864** | **3,031 / 3,031** | 0 mismatches |

- **Half sacks:** season rows fold two `DLINEHALFSACK` into one `DLINESACKS`; `season = ΣDLINESACKS +
  ⌊ΣDLINEHALFSACK/2⌋` matched on **975 / 975** defensive rows across the six tables. No unexplained mismatch.
- **`GAMERATING`** is 0 in every season row (all six tables), as the 2026-10-29 pass found.
- **TURN's one mismatch:** `SeasonOLineStats.OLINEPANCAKES` for one lineman reads 255 against a 278-row game sum.
  The field's own schema max is 255 (`minValue 0, maxValue 255`), so Madden clamped the season value; the game
  rows are not missing. MBAS and FMBL have no such clamp (0 mismatches in 30,864 and 28,779 comparisons). This is
  a data-format cap, not a loader error.
- The same internal check passes on:
  - `TURN` (30,866 comparisons, the one pancake cap; sacks 977/977; longest 3,021/3,021) and `FMBL` (28,779 comparisons, 0 mismatches; sacks 903/903; longest 2,822/2,822).
  - **Postseason `CAREER-TUNE-P5LOOP` (2026 `ConferencePlayoff`, `SEAS_YEAR = 0` vs regular-season `Game*Stats`):** `1,988` season rows — **32,564 / 32,564** sums, **3,004 / 3,004** `*LONGEST*`, **981 / 981** half-sack folds (**0 mismatches**). Confirms that Madden's `Season*Stats` (`SEAS_YEAR = 0`) tracks regular-season games only; postseason games live in `Game*Stats` / `Player.GameStats` without adding to `Season*Stats`.
  - **Multi-season `CAREER-TUNE-P5LOOPD` (2028 Week 17 / raw `SeasonWeek=16`, after two rollovers, `SEAS_YEAR = 2`):** `1,921` season rows — **31,422 / 31,422** sums, **2,903 / 2,903** `*LONGEST*`, **938 / 938** half-sack folds (**0 mismatches**).
  - **Independent audit cross-check (`audit-cp2` `M-3384`, `audit-cp` `M-3389`):** independent checkers reproduced **0 mismatches** on `SB22FIXED → MBAS`, `MBAS`, `P5LOOP` (regular season only; including postseason yields `3,446` mismatches, confirming `Season*Stats` is regular-season only), and `P5LOOPD` (`SEAS_YEAR = 2`). Field-count totals differ by script field-set definition (e.g., `31,607` sums and `3,031` `*LONGEST` vs `32,480` and `2,997` on `SB22FIXED → MBAS`), not data faults.
  - **Open follow-up on `CAREER-TUNE-P5LOOP3` (`M-3384 F2`):** `P5LOOP3` (an interrupted 2027→2028 run where 2027 offseason stages FAILED and 2028 preseason ingest crashed) shows `238` mismatches in `SEAS_YEAR = 2` (`24,436 / 24,664` sums, `2,290 / 2,300` longest, `705 / 707` sacks) confined to **62** 2027-drafted players (`pgid` 2004–2384, `year_drafted=1`), plus 2 games missing QB `GameOffensiveStats` rows. In those 62 rookies, **the `SEAS_YEAR = 2` season rows exceed the sum of their linked game rows** (for example, PGID `2075` shows `DOWNSPLAYED` `106` vs `65` and `DEFTACKLES` `3` vs `0`; `yd=1` draftees show `DOWNSPLAYED` `20` vs `8` over 2 games). Note: in `snapshot_2028.json` at `2028 PreSeason Week 1`, every player with a `SEAS_YEAR = 2` row held non-zero preseason stats (veterans included), so preseason stats do not explain why these 62 rookies diverge. Because `load_season_lines` (`pipeline/load_save.py:781-789`) stores season rows directly, an affected save would write inflated season totals into Mu's DB; this remains an open follow-up (possibly linked to `P5LOOP3`'s `Deleted`-record PGID collisions). The clean multi-season run `CAREER-TUNE-P5LOOPD` has `0` mismatches across all `201` draftees.

## 3. What was not done / resolved items

1. **Item 3's one-game in-game box-score comparison — RESOLVED (PASS, JR 2026-12-02, `M-3373`, scope clarified `M-3396`).** JR loaded `CAREER-TUNE-MBAS`, opened 2026 regular-season **Week 18, LAC 33 @ DEN 7** (raw `SeasonGame.SeasonWeek = 17`), and confirmed in-game that the score, team stats, and all rushing/passing yards match the save.
2. **Item 7 (recompute OVR on load) — documented on the 2026-10-30 evidence, not re-tested on the modded lineage (`M-3384 F4`, `M-3396`/`M-3411`).** The standing evidence is the 2026-10-30 real in-game check on `CAREER-2026SB-MODIFIED` (`docs/done/PC_MIGRATION_ARCHIVE.md:204-208` / `PROGRESSION_PLAN.md:432`: ratings edited with OVR left at 82, game displayed 93). That check was not run on the modded `CAREER-TUNE-*` / `CAREER-MUBASE` saves in Run 1 or Run 2, and no modded-lineage OVR re-check or JR acceptance of one is claimed here.
3. **Item 8 (edited body skin tone) — obsolete**, as the plan records.
4. **Postseason and season rollover (Item 5) — RESOLVED (PASS, `builder-h14` 2026-12-02)** on `CAREER-TUNE-P5LOOP`, `CAREER-TUNE-P2F`/`-P2G`, `CAREER-TUNE-P5LOOPD` (plus local snapshots `p5loop3/snapshot_2027.json` [284/284], `p5loop3/snapshot.json` [285/285], and `p2f/snapshot.json` [285/285]).
5. **Cross-save delta test (Item 6) — RESOLVED (PASS, `builder-h14` 2026-12-02)** on `CAREER-SB22FIXED` → `CAREER-TUNE-MBAS` (15 advances, 32,480/32,480 sums, 2,997/2,997 longest, 975/975 sacks, 0 mismatches).
6. **No cause is claimed for the item-1 count changes beyond what is stated** (`Highlight` capacity pruning, roster mod, longer season). The mods were not toggled to isolate effects — that would need PC runs and is not this check.
7. **Known open follow-ups carried honestly (not P4-08 blockers):** PGID recycling across season rollovers (`M-3285`, 10/2,524 shared PGIDs between 2026 and 2028 in `P5LOOPD`), `P5LOOP3`'s 62-rookie inflated `SEAS_YEAR=2` rows (`M-3384 F2`), and the clean-save missing passer row in `P5LOOPD` row 175 (`M-3384 F2b`).

## 4. Commands and queries (reproduce these)

All reads are on a copy; `pc_save_reader.mjs` already copies to a temp file and opens only the copy.

```bash
# snapshots (players, teams, games, season, reader_version 10)
node pipeline/save_reader/pc_save_reader.mjs "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-MBAS" \
  --out /tmp/opencode/mbas_snapshot.json
node pipeline/save_reader/pc_save_reader.mjs "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-TURN" \
  --out /tmp/opencode/TURN_snapshot.json
node pipeline/save_reader/pc_save_reader.mjs "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-FMBL" \
  --out /tmp/opencode/FMBL_snapshot.json

# the autosave pairs
md5sum "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-"{MBAS,MBAS-AUTOSAVE,TURN,TURN-AUTOSAVE,FMBL}

# raw-table inspector (one JSON per save: table counts, per-week retention, season-vs-game sums, box-score check)
node /tmp/opencode/p408_inspect.mjs "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-MBAS" > /tmp/opencode/MBAS.json

# the league-wide PGID scan (LeagueID + season week + md5 of the sorted PresentationId list)
node /tmp/opencode/p408_scan.mjs > /tmp/opencode/scan.json
```

The scratch scripts are **not in the repository**. They lived only in `/tmp/opencode/` on the PC, are not tracked
by Git, and are not present on the box this correction was made on, so **no reader can re-run them from a
checkout** — in particular item 2's 47-save PGID scan is not reproducible from the repo. `p408_inspect.mjs` is the
one worth keeping: it is a ~300-line read-only script built on the bundled `madden-franchise` (`dist/index.mjs`) plus
`pipeline/save_reader/lib.mjs` (`decodeRef`, `arrayRefs`, `numberedFields`), and it does all six items in one
pass. If P4-08 has to be repeated, fold it into `pipeline/save_reader/` as a `--tables` diagnostic rather than
recreating it. What it does, so the numbers above can be re-derived without it:

- **Item 1:** `franchise.getAllTablesByName(name)`, `readRecords()`, count `!record.isEmpty`; for names that span
  several tables, take the largest table and report the one-row spill tables separately (`PlayerStatRecord` is
  the exception: five real scope tables, sum them).
- **Item 2:** the reader's `players[].pgid`; sort and md5 the list; `md5sum` the files for the autosave pairs.
- **Item 3:** `SeasonGame` rows with `GameStatus` `HomeWon`/`AwayWon`; sum `HomeScoreQuarter1..4` + `HomeScoreOT`
  against `HomeScore`; count `ScoringSummaries` through `arrayRefs`; read `Home/AwayTeamStatCache` →
  `TeamStats`; sum `RUSHYARDS`/`RUSHATTEMPTS`/`PASSATTEMPTS`/`PASSTDS` from `GameOffensiveStats` +
  `GameOffensiveKPReturnStats` per game, assigning a row to the side *not* named by its `OpposingTeam` reference.
- **Item 4:** `Highlight` live rows.
- **Item 5:** bucket every row of every table named `Game*Stats` (main and spill tables) by `decodeRef(SeasonGame)`
  → `SeasonWeekType:SeasonWeek`; same for `ScoringSummary` through the `SeasonGame.ScoringSummaries` chain.
- **Item 6:** for each player, follow `Player.SeasonStats` and `Player.GameStats`; compare each `SEAS_YEAR === franchise_year` season row with the sum of the matching `RegularSeason` game rows (offence games + offence KP games for a `…Offensive…` season row; defence likewise; `*LONGEST*` including `DSECINTLONGESTRETURN` against the max); sacks with `ΣDLINESACKS + ⌊ΣDLINEHALFSACK/2⌋`; for cross-save delta, compare `later.season - base.season` against newly linked `GameStats` rows (`CAREER-SB22FIXED` → `CAREER-TUNE-MBAS`).

## 5. Artifacts

- Saves read (all on temp copies, originals untouched): `CAREER-TUNE-MBAS`, `-MBAS-AUTOSAVE`, `-TURN`, `-TURN-AUTOSAVE`, `-FMBL`, `CAREER-SB22FIXED`, `CAREER-TUNE-P5LOOP`, `CAREER-TUNE-P2F`, `CAREER-TUNE-P2G`, `CAREER-TUNE-P5LOOP3`, and `CAREER-TUNE-P5LOOPD` under `/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/` (plus local git-ignored snapshots `data/tuning/seasons/p5loop3/snapshot.json`, `snapshot_2027.json`, `snapshot_2028.json`, `data/tuning/seasons/p2f/snapshot.json`, and `data/tuning/seasons/p5loopd/seed_snapshot.json`).
- Run 1 snapshots and scratch output: `/tmp/opencode/{mbas_snapshot,TURN_snapshot,FMBL_snapshot}.json`, `/tmp/opencode/{MBAS,TURN,FMBL}.json`, `/tmp/opencode/scan.json` (not committed, not in the repository).
- Run 1 scratch scripts: `/tmp/opencode/p408_inspect.mjs`, `p408_scan.mjs`, `p408_boxall.mjs`, `p408_defscan.mjs`, `p408_pancake.mjs`, `p408_pickgame.mjs`, `p408_gamelines.mjs` — uncommitted.
- Run 2 (`builder-h14`, 2026-12-02) scratch scripts & outputs (built directly on `pipeline/save_reader/pc_save_reader.mjs` and `pipeline/save_reader/lib.mjs`): originally in the session scratch folder, archived by `audit-cp` at `data/audit_reports/audit-cp/recheck-h14-8ada0ee/builder_scratch/` (`scan_saves.mjs`, `p408_inspect.mjs`, `p408_items5_6.mjs`, `p408_clean_verify.mjs`, `multi_inspect.json`, `items5_6_out.json`, `clean_verify_out.json`).
- No database was opened; no `Madden PC` claim was taken; no pack or save was written by either builder.

## 6. Checklist verdict

The P4-08 row is ticked **☑**: **items 1–6 PASS** on the modded saves (`CAREER-TUNE-MBAS`/`-TURN`/`-FMBL`, `CAREER-SB22FIXED → CAREER-TUNE-MBAS` 15-advance delta, `CAREER-TUNE-P5LOOP` postseason + local 285-game Super Bowl snapshots `p5loop3`/`p2f`, and `CAREER-TUNE-P2F`/`-P2G`/`-P5LOOPD` multi-season rollovers, plus JR's 2026-12-02 in-game `CAREER-TUNE-MBAS` Week 18 LAC 33 @ DEN 7 check covering score, team stats, and all rushing/passing yards). Item 2 passes within a season and across Advance Week while PGID recycling across season rollovers stays open as `M-3285`. Item 7 (OVR on load) rests on the 2026-10-30 `CAREER-2026SB-MODIFIED` check (`docs/done/PC_MIGRATION_ARCHIVE.md:204-208`, documented honestly without claiming a modded-lineage re-check or JR acceptance of one, `M-3396`/`M-3411`), and item 8 is obsolete.

## 7. Run 3 — 2026-12-16 (`closeout-preflight`): re-run on the saves now on PC-1

**Check:** `CLOSE_OUT_CHECKLIST.md` **P7-02** — *Re-run the §5.4 save checks on the modded save (P4-06). All pass.*
**Run 3:** 2026-12-16, `closeout-preflight` (`deepseek-v4.1-flash`, OpenCode Go, HANDOFF `M-5099`), offline checks
on copies (`pipeline/save_reader/pc_save_reader.mjs` reader v12 + a raw `madden-franchise` 4.4.1 inspector; no
Madden launch, no PC key, no save, pack or database write). **Verdict: PASS — items 1–6 pass on the modded saves
present on PC-1.**

**What exists on PC-1 on 2026-12-16.** The Run 1/Run 2 saves of the P4-06 lineage (`CAREER-TUNE-MBAS`, `-TURN`,
`-FMBL`, `-P5LOOP`, `-P2F`, `-P2G`, `-P5LOOP3`, `-P5LOOPD`) are no longer in the saves folder. The modded saves
of the same franchise (`LeagueID` 1287775425, `CAREER-MU2026` base, `Mu Base` and the P4-06 supersim pack) that
remain and carry a complete season are the six fatigue-probe full 2026 seasons and the clean 2028 rollover save:

| Save | mtime (UTC) | `md5` | State | Lineage |
|---|---|---|---|---|
| `CAREER-TUNE-FATBASE` | 2026-12-14 14:45 | `6991ccb44b97c3847ab46e9e1949c73a` | 2026 Wildcard Playoff (week 18): 48 preseason + 272 regular played | fatigue-probe P0 (0.5 / 2.1) |
| `CAREER-TUNE-FATTHRA` | 2026-12-14 16:19 | `6df99f36a5511235cec284e25c593713` | same | fatigue-probe P1 (0.4 / 2.1) |
| `CAREER-TUNE-FATTHRB` | 2026-12-14 17:08 | `eb755f733977d9e736762621fae4dd08` | same | fatigue-probe P2 (0.6 / 2.1) |
| `CAREER-TUNE-FATMRBA` | 2026-12-14 17:43 | `dbef0b0325b46607fae51bc8fcb5d360` | same | fatigue-probe P3 (0.5 / 1.9) |
| `CAREER-TUNE-FATMRBB` | 2026-12-14 18:19 | `aaada3e2896459302733468d2a8bcfe7` | same | fatigue-probe P4 (0.5 / 2.3) |
| `CAREER-TUNE-FATCOMB` | 2026-12-14 20:21 | `af1eff983ab1a9583a1be8ba49914e75` | same | fatigue-probe P7 (0.4 / 2.3), the accepted `fatrot-1` shape |
| `CAREER-TUNE-FATWINDC` | 2026-12-15 21:02 | `4fa973b8b0016edab5f902aff97998d7` | 2028 OffSeason stage 1 (franchise year 2): 48 preseason + 272 regular + 13 postseason played | FATWINDC, after two 2026→2027→2028 rollovers |

The six 2026 Wildcard saves are clones from the same pruned `CAREER-MU2026` week-2 base as Run 2's
`CAREER-TUNE-MBAS` line, built for the 2026-12-14 fatigue-rotation probe; `CAREER-TUNE-FATWINDC` is the clean
multi-season rollover save. Other `CAREER-TUNE-*` saves in the folder were scanned for Item 2 only: the 2026 weeks
0–3 saves (`-CPUOCR`, `-FATWINDB`, `-FATWINDOW`, `-FATWINDOWTWO`, `-P6REHEARSAL`) and the 2027–2029
tuning/rehearsal saves (`-P6REH`, `-P6REH3`, `-P6WINDOW`, `-PROTORUNB`, `-PROTORUNC`, `-RPLY`, `-WNDW`). Mods were
not toggled to isolate effects, and no cause is claimed beyond the stated facts.

### 7.1 Item 1 — Opens: **PASS**

`pc_save_reader.mjs` (reader v12) and the raw `madden-franchise` 4.4.1 inspector open all seven saves with the
bundled Madden 27 schema; the only stderr line is the expected `Highlight` generic-schema warning. Every §5.3
table is present. Counts are **live records / allocated capacity** of the largest table; `GameDefensiveStats`
spills one-row tables past 13,500 (main + spill total); `PlayerStatRecord` sums its five scope tables (1,585 =
297 + 322×4).

| Table | FATBASE | FATTHRA | FATTHRB | FATMRBA | FATMRBB | FATCOMB | FATWINDC |
|---|---:|---:|---:|---:|---:|---:|---:|
| `SeasonGame` | 348 / 429 | 348 / 429 | 348 / 429 | 348 / 429 | 348 / 429 | 348 / 429 | 334 / 429 |
| `GameOffensiveStats` | 6,361 / 7,700 | 6,519 / 7,700 | 6,449 / 7,700 | 6,447 / 7,700 | 6,489 / 7,700 | 6,485 / 7,700 | 6,659 / 7,700 |
| `GameDefensiveStats` (main + spill) | **14,560** (13,500 + 1,060) | **14,561** (1,061) | **14,472** (972) | **14,522** (1,022) | **14,494** (994) | **14,631** (1,131) | **14,245** (745) |
| `GameKickingStats` | 1,087 / 1,500 | 1,088 / 1,500 | 1,087 / 1,500 | 1,088 / 1,500 | 1,085 / 1,500 | 1,086 / 1,500 | 1,138 / 1,500 |
| `GameOLineStats` | 4,577 / 6,120 | 4,601 / 6,120 | 4,588 / 6,120 | 4,604 / 6,120 | 4,583 / 6,120 | 4,598 / 6,120 | 5,026 / 6,120 |
| `GameOffensiveKPReturnStats` | 784 / 1,200 | 796 / 1,200 | 748 / 1,200 | 770 / 1,200 | 766 / 1,200 | 786 / 1,200 | 988 / 1,200 |
| `GameDefensiveKPReturnStats` | 121 / 550 | 113 / 550 | 121 / 550 | 122 / 550 | 123 / 550 | 109 / 550 | 34 / 550 |
| `ScoringSummary` | 167 / 620 | 142 / 620 | 158 / 620 | 159 / 620 | 147 / 620 | 155 / 620 | 12 / 620 |
| `Highlight` | **0 / 512** | 0 / 512 | 0 / 512 | 0 / 512 | 0 / 512 | 0 / 512 | 0 / 512 |
| `PlayerStatRecord` | 1,585 | 1,585 | 1,585 | 1,585 | 1,585 | 1,585 | 1,585 |
| `Player` (exported) | 3,238 | 3,238 | 3,238 | 3,238 | 3,238 | 3,238 | 3,442 |

The other §5.3 tables in each save: `NewsCenterArticle` 31 / 27 / 32 / 27 / 28 / 24 of 100 on the six 2026 saves
and 3 of 100 on FATWINDC; `Injury` **0 / 350** in all seven (the table is empty as in Run 2; injuries live on
`Player`'s fields); `MorphHead` 0 / 33; `HistoryEntry` 62,260 / 61,787 / 62,413 / 62,330 / 62,289 / 62,044 of
62,431 (two tables: 1 + 62,430) on the 2026 saves and 60,974 / 62,431 on FATWINDC; `PlayerStatRecord` is
297 + 322×4 + 0 / 32 for every save. `CAREER-TUNE-FATWINDC` has 3 `Deleted` raw `Player` rows and the 2026 saves
86 each; the reader drops them.

### 7.2 Item 2 — PGIDs stable: **PASS within a season and across Advance Week; rollover recycling open as M-3285**

| Test | Result |
|---|---|
| Players exported, six 2026 Wildcard saves | **3,238** each, **0 duplicate PGIDs** (reader snapshot and raw `Player` table) |
| PGID set across 2026 week states | **identical set, md5 `e7b9e8b8f3`**, in all **11 non-autosave 2026-season saves** in the folder (`CPUOCR`, the six `FAT*` full-season saves, `FATWINDB`, `FATWINDOW`, `FATWINDOWTWO`, `P6REHEARSAL`), spanning week 0 to Wildcard Playoff (week 18) |
| Autosave pairs | **byte-identical** (`md5`) for the six `FAT*` saves, `FATWINDC`, `FATWINDOW` and `WNDW`; the other pairs differ (normal where the save was loaded/simmed after the autosave; excluded) |
| FATWINDC (2028, after two rollovers) | **3,442** exported players, **0 duplicates** (3 `Deleted` rows), PGID set md5 `3bf530ac96` — different from 2026 after the drafts/rollovers |
| All 20 non-autosave `CAREER-TUNE-*` saves | 0 duplicate PGIDs in 18; **`P6REH3` and `P6WINDOW`** (2027 lineage) each show **1** duplicate `pgid 2548` — `Julian Felix` (Draft, row 2050) + `Jordan Phillips` (Retired, row 2119), the known recycled PGID of `M-3285`, unchanged and still open |

### 7.3 Item 3 — Simmed games filled: **PASS (offline)**

| Save | Played games | Quarter sums = final | Team box present | Passing attempts | Passing TDs | Rushing attempts | Rushing yards |
|---|---|---:|---:|---:|---:|---:|---:|
| FATBASE | 320 = 48 pre + 272 reg | 320 / 320 | 320 / 320 | 544 / 544 | 544 / 544 | **544 / 544** | **544 / 544** |
| FATTHRA | 320 | 320 / 320 | 320 / 320 | 544 / 544 | 544 / 544 | 544 / 544 | 544 / 544 |
| FATTHRB | 320 | 320 / 320 | 320 / 320 | 544 / 544 | 544 / 544 | 544 / 544 | 544 / 544 |
| FATMRBA | 320 | 320 / 320 | 320 / 320 | 544 / 544 | 544 / 544 | **543 / 544** | **543 / 544** |
| FATMRBB | 320 | 320 / 320 | 320 / 320 | 544 / 544 | 544 / 544 | 544 / 544 | 544 / 544 |
| FATCOMB | 320 | 320 / 320 | 320 / 320 | 544 / 544 | 544 / 544 | **542 / 544** | **542 / 544** |
| FATWINDC | 333 = 48 pre + 272 reg + 13 post | 333 / 333 | 333 / 333 | 544 / 544 | 544 / 544 | **538 / 544** | **538 / 544** |

- Counts for passing/rushing are regular-season team-games (272 × 2 = 544 per save; 13 FATWINDC postseason
  games = 26 more team-games, all passing and rushing attempts/yards **26 / 26**). The rushing misses are the
  same one-direction **team-over-player** pattern Run 2 recorded: 9 team-games in all (1 FATMRBA, 2 FATCOMB,
  6 FATWINDC), each the team box carrying 1–2 more rushing attempts than the summed player lines (for example
  FATWINDC row 197 home 33 vs 31); passing is exact everywhere. No per-player row exists for the extra rush
  (kneel/aborted-play hypothesis, unmeasured); the reader keeps team box and player lines separate.
- **Scoring summaries (latest played week only):** the six 2026 saves hold the 2026 regular Week 18
  (`SeasonWeek = 17`) summaries — 167 / 142 / 158 / 159 / 147 / 155 live rows — and `FATWINDC` holds only the
  Super Bowl (`SeasonWeek = 22`, 12 rows); no earlier week or preseason scoring summaries remain.
- Item 3's in-game cross-check was not repeated (offline run); JR's 2026-12-02 `CAREER-TUNE-MBAS` Week 18 check
  stands for the modded lineage.

### 7.4 Item 4 — `Highlight` rows: **PASS**

**0 live rows of 512** in all seven saves (`FAT*` and `FATWINDC`), matching Run 2 and the 2026-10-29 pass. Whether
a game JR plays fills it remains untested by this check.

### 7.5 Item 5 — Retention: **PASS (full seasons + two rollovers)**

- **Six 2026 Wildcard saves:** all **18 regular weeks** (`SeasonWeek` 0–17) are present in every `Game*Stats`
  table. `GameDefensiveStats`' 13,500-row main table is exactly full and the season spills **972–1,131 one-row
  spill tables** (14,472–14,631 defensive rows; the low `GameDefensiveKPReturnStats` 109–123 / 550 are games with
  no defensive return, not purged rows). The other five tables stay inside capacities (Off 6,361–6,519 / 7,700;
  Kick 1,085–1,088 / 1,500; OLine 4,577–4,604 / 6,120; OffKP 748–796 / 1,200).
- **FATWINDC (2028, after two rollovers):** all 18 2028 regular weeks + **6 Wildcard + 4 Divisional + 2
  Conference + 1 Super Bowl** (333 played games) survive; main defense 13,500 full + **745 one-row spill**
  tables (14,245); Off 6,659 / 7,700, Kick 1,138 / 1,500, OLine 5,026 / 6,120, OffKP 988 / 1,200, DefKP 34 / 550.
  Entering 2028 cleared prior-season `Game*Stats` (only 2028 rows remain) while `Season*Stats` retains
  `SEAS_YEAR` **0, 1 and 2** — Offensive 396 / 463 / 473, Defensive 884 / 924 / 939, Kicking 66 / 65 / 69, OLine
  354 / 365 / 396, Offensive KP 102 / 95 / 94, Defensive KP 9 / 6 / 6 (plus the prior-year `SEAS_YEAR = -1` rows
  Run 2 recorded).
- `CAREER-TUNE-RPLY` (2029, inspected only) keeps `SEAS_YEAR` 0/1/2 season rows but only 619 prior-season
  `Game*Stats` rows survive its rehearsal rollover, so it is not a clean Item 3/5/6 subject and was not used for
  the verdict.

### 7.6 Item 6 — Season rows match: **PASS (0 unexplained mismatches; `OLINEPANCAKES` clamp only)**

Every current-year season row is compared field-by-field with the sum of the same player's linked
regular-season game rows (running maximum for `*LONGEST*`; sacks `ΣDLINESACKS + ⌊ΣDLINEHALFSACK / 2⌋`).

| Save | Current-year season rows | Summed fields matched | `*LONGEST*` = max | Half-sack folds | Mismatches | `OLINEPANCAKES` clamp rows (stored 255) |
|---|---:|---:|---:|---:|---:|---|
| FATBASE | 1,936 | 31,449 / 31,450 | 2,857 / 2,857 | 954 / 954 | **1** — clamp | Ronnie Stanley 255 vs 256 (17 games) |
| FATTHRA | 1,934 | 31,587 / 31,590 | 2,885 / 2,885 | 956 / 956 | **3** — clamp | Jordan Mailata 255 vs 272; Penei Sewell 255 vs 260; Trent Williams 255 vs 261 |
| FATTHRB | 1,960 | 31,854 / 31,856 | 2,914 / 2,914 | 959 / 959 | **2** — clamp | Aaron Brewer 255 vs 275; Penei Sewell 255 vs 267 |
| FATMRBA | 1,931 | 31,448 / 31,448 | 2,864 / 2,864 | 955 / 955 | **0** | — |
| FATMRBB | 1,949 | 31,709 / 31,710 | 2,893 / 2,893 | 958 / 958 | **1** — clamp | Penei Sewell 255 vs 259 |
| FATCOMB | 1,958 | 31,712 / 31,712 | 2,884 / 2,884 | 958 / 958 | **0** | — |
| FATWINDC (`SEAS_YEAR = 2`) | 1,977 | 32,189 / 32,190 | 2,984 / 2,984 | 945 / 945 | **1** — clamp | Aaron Brewer 255 vs 258 (16 games) |

All **8** mismatches across the seven saves are `SeasonOLineStats.OLINEPANCAKES` stored at the schema maximum
`255` (`minValue 0, maxValue 255`) against a 256–275 game sum — the same data-format cap Run 2 found on
`CAREER-TUNE-TURN`, not missing game rows. `FATWINDC` is compared on regular-season game rows only
(`Season*Stats` is regular-season only, as Run 2 confirmed on `P5LOOP`; including the 13 postseason games yields
expected mismatches only). `GAMERATING` is 0 in every season row, as before.

### 7.7 What was not done

1. No save, pack or database was written, and Madden was not launched; every read used a temp copy.
2. No new in-game box-score comparison (offline run); JR's 2026-12-02 `CAREER-TUNE-MBAS` Week 18 check stands.
3. Item 7 (recompute OVR on load) was not re-tested on the modded lineage; it still rests on the 2026-10-30
   `CAREER-2026SB-MODIFIED` evidence (`M-3396`/`M-3411`). Item 8 is obsolete.
4. Standing open follow-ups unchanged: `M-3285` rollover PGID recycling (seen in `P6REH3`/`P6WINDOW`),
   `P5LOOP3`'s 62-rookie `SEAS_YEAR=2` inflation (not present in these saves), and the clean-save missing passer
   row in `P5LOOPD` row 175 (not re-checked).
5. Run 3 scratch scripts and outputs are in `/tmp/opencode/` (`p408_run3.mjs`, `p408_scan_run3.mjs`,
   `p408_run3_<save>.json`, `p408_scan_run3.jsonl`), not committed, like Run 1/Run 2's scratch.

### 7.8 Verdict

**P4-08 / P7-02 PASS** on `CAREER-TUNE-FATBASE`/`-FATTHRA`/`-FATTHRB`/`-FATMRBA`/`-FATMRBB`/`-FATCOMB` (2026
Wildcard Playoff) and `CAREER-TUNE-FATWINDC` (2028 OffSeason after two rollovers): items 1–6 pass, with the
`M-3285` rollover PGID-recycling caveat and the `OLINEPANCAKES` schema clamp recorded exactly as in Run 2; item 7
rests on the 2026-10-30 evidence and item 8 is obsolete. `CLOSE_OUT_CHECKLIST.md` **P7-02** is ticked ☑.
