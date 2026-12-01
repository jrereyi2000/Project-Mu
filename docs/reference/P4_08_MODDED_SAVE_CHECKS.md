# P4-08 — The §5.4 save checks on the modded saves

**Check:** `docs/CLOSE_OUT_CHECKLIST.md` P4-08 (V2 §7.3 item 3) — re-run the eight `docs/done/PC_MIGRATION_PLAN.md`
§5.4 save checks on the **modded** saves. The 2026-10-29 pass ran them on the throwaway, unmodded
`CAREER-WEEK1/2/3`; sim and roster mods change the numbers.
**Run:** 2026-11-30, `builder-112` (`deepseek-v4.1-flash`, OpenCode Go). Offline: every save is copied to a temp
file and only the copy is opened; **no save, pack, `Mu Base`, `Mu Tune` or database was written, moved or
re-saved, and the game was not launched.**
**Verdict: items 1, 2 and 4 pass; items 5 and 6 are PARTIAL (5: the regular season fits only via spill,
postseason and rollover untested; 6: the internal season-vs-game test passes, the cross-save delta was not
run). Item 3 passes on everything that can be measured offline, but its one-game in-game box-score comparison is
JR's and is blocked — so the P4-08 row stays ☐ with that item named.**
Item 5 is now measured on a **complete 18-week regular season**: every week survives, but only because
`GameDefensiveStats` has reached its 13,500-row capacity and Madden has spilled the newest week's rows into
separate one-row tables. Season rollover was not tested.

## 1. Method

| Save | mtime (EST / UTC) | How read | What it is |
|---|---|---|---|
| `CAREER-TUNE-MBAS` | 2026-11-30 12:36 / 17:36Z | `pc_save_reader.mjs` + a scratch table inspector (§5) | The P4-07 verification save. **2026 regular season complete (272 games played), at the Wild Card stage** (`CurrentWeek` 18, `WildcardPlayoff`): season year 2026, franchise year 0, `Franchise.LeagueID` 1287775425, 5,662,392 bytes. |
| `CAREER-TUNE-MBAS-AUTOSAVE` | 2026-11-30 12:36 / 17:36Z | `md5sum` + inspector | **Byte-identical to `CAREER-TUNE-MBAS`** (`1ed9b1c9bee7d89564919f5ca1945a99`). |
| `CAREER-TUNE-TURN` | 2026-11-30 11:16 / 16:16Z | same | The fumble probe's third repeat: a different week-18 run on the same base pack, same league id. Corroborates the full-season results. |
| `CAREER-TUNE-TURN-AUTOSAVE` | 2026-11-30 11:16 / 16:16Z | `md5sum` + inspector | **Byte-identical to `CAREER-TUNE-TURN`** (`6945740df7246994bc4fb45e5f7cdb6f`). |
| `CAREER-TUNE-FMBL` | 2026-11-30 10:44 / 15:44Z | same | A clone of the base save `CAREER-SB22FIXED` that was never simmed: CurrentWeek 3, and its 96 played games (48 preseason + 48 regular, weeks 0–2) are identical to SB22FIXED's and to the first 96 in MBAS and TURN. **No game in it was simmed under a tuning pack, so it is not a control for the modded sim**; it shows only the base's week-3 state. |

Counts are **live (non-empty) records**, not allocated capacity. A `Game*Stats` name can be spread over more than
one physical table (Madden spills rows out of a full table — §2, item 5); those are counted where noted.
`PlayerStatRecord` is five real tables, one per `PlayerStatRecordScope`; its 1,585 rows are the sum of the five.

The unmodded figures in the right-hand columns are the 2026-10-29 results recorded in `PC_MIGRATION_PLAN.md` §5.4.

## 2. Results

### Item 1 — Opens: **PASS**

`madden-franchise` 4.4.1 opens all three saves with the bundled Madden 27 (schema 620) schema. Every §5.3 table
is present. The only stderr line is the library's expected *"Schema doesn't exist for this table. Generating
generic schema from table header..."* for `Highlight` — the same table the 2026-10-29 pass found had no schema
entry. No read error.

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

### Item 2 — PGIDs stable: **PASS**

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

**Across an advance:** `CAREER-TUNE-MBAS` is cloned from `CAREER-SB22FIXED`
(`data/tuning/runs/mu-base-verify/verify.py:25`). The reader on copies gives SB22FIXED (week index 3) and MBAS
(week index 18) the identical 3,238-PGID set, 0 duplicates, 0 only-in-either: one branch, 15 advances apart
(audit-cp, batch3 recheck of M-3258). The autosaves are byte-identical copies, and FMBL is a never-simmed clone of
the same base, so it is not an independent ancestor.

### Item 3 — Simmed games filled: **PASS offline, one in-game comparison BLOCKED on JR**

| Check | MBAS | TURN | FMBL |
|---|---|---|---|
| Played games (`HomeWon`/`AwayWon`) | **320** = 48 preseason + 272 regular | 320 | 96 = 48 + 48 |
| Quarter scores sum to the final (incl. OT) | **320 / 320** | 320 / 320 | 96 / 96 |
| Scoring summaries present | **16 / 16** in regular week 17 (162 plays); 0 in weeks 0–16 and 0 in preseason | 16 / 16 week 17 (180) | 16 / 16 week 2 (148) |
| Team box score present for every played game | **320 / 320** | 320 / 320 | 96 / 96 |
| Team box vs summed player lines — passing attempts | **544 / 544** team-games | 544 / 544 | 96 / 96 |
| Team box vs summed player lines — passing TDs | **544 / 544** | 544 / 544 | 96 / 96 |
| Team box vs summed player lines — rushing attempts | **525 / 544** | 525 / 544 | 93 / 96 |
| Team box vs summed player lines — rushing yards | **526 / 544** | 526 / 544 | 93 / 96 |
| The unmodded pass's 64-team-game sample (two latest weeks) | 63 / 64 rushing, **64 / 64** passing | 63 / 64 | 61 / 64 (weeks 1–2) |

Notes:

- **Scoring summaries now survive only the latest regular week** (week 17 here, week 2 in the week-3 save), not
  the latest two as the 2026-10-29 pass found. The loader already has to read every week for this reason; the
  difference is recorded so nobody assumes two weeks are available at the end of a season.
- The 19 rushing misses (3.5 % of 544 team-games) are all in one direction: **the team box has up to 3 more
  attempts** (row 142, the worst, reads 26 against the summed lines' 23) **and more yards than the summed player
  lines**, and passing is exact. The same three games also miss in the week-3 save (weeks 1–2), before the tuned
  pack was in play, so 3 of the 19 sit in games outside its sim and 16 inside it. The pattern is consistent with a
  rush the game credits to the team and not to a player (a kneel/aborted play) — **a hypothesis, unmeasured**: no
  per-player row exists for it in `GameOffensiveStats` or `GameOffensiveKPReturnStats`, and
  `UnpublishedGameStats` is empty. The reader keeps the team box and the player lines separate, so this is a
  one-play difference between the two views, not lost data. The unmodded pass
  reported 64/64 on its sample; the modded season's sample is 63/64 with this same pattern.
- **Still needs JR — the one-game in-game comparison.** In `CAREER-TUNE-MBAS`, open **2026 regular season week 17,
  LAC 33 @ DEN 7** (`SeasonGame` row 317, `IsSimmed` true; the box is clean on every field above) and compare the
  in-game box score with the save:
  - team: LAC **80 rush yards / 32 attempts, 34 pass attempts, 3 pass TDs, 371 total yards**; DEN **79 / 17,
    41 pass attempts, 0 pass TDs, 277 total yards**;
  - individual: **Justin Herbert 34 pass attempts, 24 completions, 224 yards, 3 TD, 0 INT**; **Bo Nix 41
    attempts, 19 completions, 149 yards, 0 TD, 4 INT**; **Omarion Hampton 20 carries for 49 yards**; **RJ Harvey
    11 carries for 41 yards**.
  This is the only part of item 3 that cannot be done offline, and it is why the P4-08 row stays ☐.

### Item 4 — `Highlight` rows: **PASS**

**0 live rows** in all three saves, of 512 capacity (`prune_capacity.mjs` reduced the clones' 3,200-row allocation
to 512). Confirms the 2026-10-29 result: `Highlight` is not filled for CPU-simmed games. Whether it fills for a
game JR plays is still unknown and is unchanged by this check.

### Item 5 — Retention: **full 18-week regular season fits, but only via spill; rollover untested**

`CAREER-TUNE-MBAS` is a complete 2026 regular season (`SeasonWeek` 0–17, 16 games a week). Rows per week, bucketed
by each stat row's `SeasonGame` reference:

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

- **Oldest week present: week 0 — the season's first week** — in every `Game*Stats` table, and every week has a
  stat row for **all 16 games** (18/18 weeks complete; the low `GameDefensiveKPReturnStats` counts are games with
  no defensive return, not purged rows).
- **The defense table does not have room for the season it just played.** The main `GameDefensiveStats` table is
  exactly full (13,500), and the newest week's excess has spilled into **123 separate one-row tables** (all week
  17): 13,623 defensive rows in total. TURN shows the same at 243 spilled rows (13,743) and `CAREER-TUNE-DSBX`
  at 202 (13,702); the week-3 save has none. The reader follows `Player.GameStats` through those tables and reads
  all 13,623, so no data is lost in the save or the snapshot — but there is **zero headroom for the six Wild Card
  games already scheduled in this save**, let alone a postseason.
- The unmodded pass projected ~19 weeks of defense at its observed ~700 rows a week. The modded season needed
  757 rows a week (13,623/18) and hit the 13,500-row wall in week 17. A full regular season fits; the next games
  will have to spill or push week 0 out.
- **Season rollover: not tested.** Two 2027-week-0 saves exist in the same league id (`CAREER-TUNE-P2F`,
  `CAREER-TUNE-P2G`), but they are outside this check's assigned read set and their provenance is not known. A
  spot read shows all six `Game*Stats` tables empty at 2027 week 0, which is consistent with per-game rows not
  surviving a rollover, but that is an observation, not a controlled test — do not cite it as the answer.
- `HistoryEntry` (not a per-game table) is also near its wall: 62,303/62,430 in MBAS and 62,424/62,430 in TURN.

### Item 6 — Season rows match: **PARTIAL (internal test passes; the cross-save week-delta test was not run)**

The direct cross-save delta was not run. A traced pair exists — `CAREER-SB22FIXED` (week 3) → `CAREER-TUNE-MBAS`
(week 18), 15 advances on one branch — but it was identified after this check, and the inspector that would run it
is not in the repository (§4). The equivalent internal test was run: every
current-year season row was compared field-by-field with the sum (and the running maximum for `*LONGEST`) of
the same player's linked per-game rows. A player's season row can sit in the `…KPReturn` table while holding all
his offensive or defensive stats, so those rows were compared against the union of both game tables.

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
- The same internal check passes on TURN (30,866 comparisons, the one pancake cap; sacks 977/977; longest
  3,021/3,021) and FMBL (28,779 comparisons, 0 mismatches; sacks 903/903; longest 2,822/2,822).
- Because season totals are exactly the sum of the rows already linked, a week-on-week change *is* the newly
  linked week's rows by construction; what is missing is the observed cross-save delta, not the property.

## 3. What was not done / blocked on JR

1. **Item 3's one-game in-game box-score comparison — blocked on JR.** He needs to load `CAREER-TUNE-MBAS` in
   the game, open 2026 regular-season **week 17, LAC 33 @ DEN 7**, and compare the box score with the numbers in
   item 3 above. This is the only item 3 element that cannot be read from the save.
2. **Item 7 (recompute OVR on load) — not done.** It needs an edited save loaded in-game; unchanged from
   2026-10-29 and out of scope for this check.
3. **Item 8 (edited body skin tone) — obsolete**, as the plan records.
4. **Season rollover — not tested** (see item 5). The 18-week regular season is tested; a postseason and a second
   season are not.
5. **The direct season-delta test** (two saves a week apart in one branch) — not run;
   `CAREER-SB22FIXED` → `CAREER-TUNE-MBAS` is a usable pair (15 advances).
6. **No cause is claimed for the item-1 count changes beyond what is stated** (`Highlight` capacity pruning,
   roster mod, longer season). The mods were not toggled to isolate effects — that would need PC runs and is not
   this check.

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
- **Item 6:** for each player, follow `Player.SeasonStats` and `Player.GameStats`; compare the season row with the
  sum of the game rows (offence games + offence KP games for a `…Offensive…` season row; defence likewise;
  `*LONGEST` against the max); sacks with `ΣDLINESACKS + ⌊ΣDLINEHALFSACK/2⌋`; skip `SEAS_YEAR` ≠ 0.

## 5. Artifacts

- Saves read: the five named above, under `/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/`; unchanged.
- Snapshots and scratch output: `/tmp/opencode/{mbas_snapshot,TURN_snapshot,FMBL_snapshot}.json`,
  `/tmp/opencode/{MBAS,TURN,FMBL}.json`, `/tmp/opencode/scan.json` (not committed, not in the repository).
- Scratch scripts: `/tmp/opencode/p408_inspect.mjs` (worth keeping — see §4), `p408_scan.mjs`,
  `p408_boxall.mjs`, `p408_defscan.mjs`, `p408_pancake.mjs`, `p408_pickgame.mjs`, `p408_gamelines.mjs` — all
  **uncommitted and not in the repo**, so the raw-table counts and item 2's 47-save scan cannot be re-derived
  from a checkout until one is folded into `pipeline/save_reader/` as §4 suggests.
- No database was opened; no `Madden PC` claim was taken; no pack or save was written.

## 6. Checklist verdict

The P4-08 row stays **☐**: items **1, 2 and 4 pass** on the modded saves and are recorded in the row, items **5 and
6 are PARTIAL** (rollover and postseason; the cross-save delta), but item **3** is incomplete without JR's in-game
box-score comparison, and item 7 (OVR on load) still needs an edited save loaded. The row names both. Item 5's
*season-rollover* half and item 6's *cross-save delta* are recorded as untested rather than passed.
