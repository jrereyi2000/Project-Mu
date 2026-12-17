# T-35 data gaps research — real-NFL datasets and proxies built or planned

**Run:** 2026-12-17 by `deepseek-v4.1-flash` (`t35-data-gaps`), HANDOFF M-5327, under JR's 2026-12-16
decision on tradeoff T-35 ("we should just dispatch a researcher to build it ourselves").

**Scope:** fill the four data gaps named by T-35 / T-36 and `docs/reference/P5_REPORT_READINESS.md`
D1–D4 with public real-NFL data where it exists, a defensible proxy where it does not, and an honest
"not public" where neither does. Offline and read-only: no canonical/live database writes, no PC or
Madden, no paid APIs, no edits to P5 schema/migration/comparator files owned by `p5-gaps-closure`.
Raw bulk files stay in the git-ignored `data/history/.cache/`; committed files are compact derived
tables/reports with source and licence notes.

**Built in this session (all on main in one commit, trailer `Model: deepseek-v4.1-flash`):**

| Gap | Tool | Committed derived output | What it is |
|---|---|---|---|
| a. snapshot-origin entry seasons | `tools/t35_entry_seasons.py` (`build`, `resolve`) | `data/history/nfl_entry_seasons.csv` (8,769 real players, rookie 1996–2026) | real `rookie_season`/draft facts from nflverse `players` + `draft_picks` + cached rosters; snapshot resolver measures the replay proxy against reality |
| b. own-position started metric | `tools/t35_started_proxy.py` (`build`) | `data/history/nfl_started_proxy_2015_2025.csv` (2,821 drafted players 2015–2025), `data/history/t35_started_proxy_by_round.csv` | P1 snap-share ≥50% of team side snaps at own position, ≥8 such REG games = started season; P2 own-position slot replay; calibrated against PFR `draft_picks.seasons_started` |
| c. HC/coordinator/GM tenures & hire outcomes | `tools/t35_hc_tenures.py`, `tools/t35_wiki_staff.py` (`fetch`, `build`) | `data/history/nfl_hc_tenures_1999_2025.csv` (248 stints), `nfl_hc_team_seasons_1999_2025.csv` (904 team-seasons), `nfl_staff_2015_2025.csv` (1,409 role rows), `nfl_staff_tenures_2015_2025.csv` (550 stints) | HC stints/outcomes from cached nflverse `games.csv`; GM/HC/OC/DC observations from Wikipedia team-season `{{NFL final staff}}` tables with revision ids |
| d. contracts / cash / cap | `tools/t35_contracts_cash.py` (`fetch`, `build`; pyarrow via `.venv`) | `data/history/nfl_team_cash_cap_2015_2025.csv` (352 team-seasons), `nfl_contracts_by_type_2015_2025.csv` (105 rows) | deduplicated OTC season_history cash/cap per team-season and contract-type/APY counts, validated against the official NFL cap; facility ledger explicitly not invented |

Tests: `tests/test_t35_data_gaps.py` (9 offline synthetic-fixture tests; no network/DB/PC).
Reports (git-ignored): `verify_output/t35/{entry_seasons,started_proxy,hc_tenures,wiki_staff,contracts_cash}.md`
and matching JSON summaries.

---

## 0. Source ledger (accessed/fetched 2026-12-17)

| Source | URL / release | Date evidence | Licence / terms | Used for |
|---|---|---|---|---|
| nflverse-data releases | `https://github.com/nflverse/nflverse-data/releases` (GitHub API list: 25 releases, 4,376 files at 2026-10) | 2026-12-17 | repository [CC-BY-4.0](https://github.com/nflverse/nflverse-data/blob/main/LICENSE.md); **third-party-sourced releases keep upstream terms**; nflverse.com licensing notes CC-BY-SA for FTN only | players, draft_picks, rosters, snap_counts, schedules/games, depth_charts, contracts |
| nflverse `players` | `…/download/players/players.csv` | release timestamp in release | nflverse-data CC-BY-4.0 | `rookie_season`, draft fields, position, last season |
| nflverse `draft_picks` | `…/download/draft_picks/draft_picks.csv` | 2026 | nflverse-data CC-BY-4.0 (PFR-sourced career columns; see below) | draft class, `seasons_started` calibration target, `w_av` |
| nflverse `rosters` | `…/download/rosters/roster_<year>.csv` (1999–2025 cached) | 2026-12-17 | nflverse-data CC-BY-4.0 | first roster season cross-check (`entry_year`/`rookie_year`) |
| nflverse `snap_counts` | `…/download/snap_counts/snap_counts_<year>.csv` (2015–2025 cached; release also has 2012–2026) | 2025 files 2026-09-24 | **Pro Football Reference data** redistributed by nflverse-pfr (GPL-3.0 repo); nflreadr: "provided by Pro Football Reference" | own-position snap-share and slot-rank started metric |
| nflverse `schedules` (`games.csv`) | `…/download/schedules/games.csv` | cached 2026-11-06 | nflverse-data CC-BY-4.0 | head coaches per game (`home_coach`/`away_coach`) 1999–2025, scores, game type |
| nflverse `depth_charts` | `…/download/depth_charts/depth_charts_<year>.parquet` (2001–2026) | sampled 2026-12-17 | nflverse-data CC-BY-4.0 (licensed release) | inventory only: schema changed in 2025 (`depth_team`/`formation`/`depth_position` → `dt`/`pos_rank`/`pos_slot`); not used in the primary metric |
| nflverse `contracts` | `…/download/contracts/historical_contracts.parquet` (11,448,562 B; release `timestamp.json` last_updated `2026-12-17 02:01:34 EST`) | fetched 2026-12-17 | release says "Historical Contract Data from OverTheCap.com"; nflverse-data CC-BY-4.0, **OverTheCap terms assert ownership and prohibit systematic retrieval/redistribution without consent** (https://overthecap.com/terms-and-conditions) | cash/cap/contract aggregates; see licensing flag §4 |
| NFL official salary cap | https://operations.nfl.com/calendar-events/nfl-free-agency/nfl-salary-cap | accessed 2026-12-17 (web search result; table 1994–2026) | NFL public reference page (no open licence; facts) | validation of OTC `cap_percent`-implied cap |
| Wikipedia MediaWiki API | `https://en.wikipedia.org/w/api.php` (`action=query&prop=revisions&redirects=1`), article example https://en.wikipedia.org/wiki/2024_Kansas_City_Chiefs_season | fetched 2026-12-17, 352 pages in 9 batch requests (~0.5 s apart, named UA) | **CC BY-SA 4.0** (Wikimedia Terms of Use §7; https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use); User-Agent policy and API etiquette followed | GM/HC/OC/DC staff observations by season, per-row revision id/timestamp/URL |
| Pro-Football-Reference coach pages | https://www.pro-football-reference.com/coaches/ | probed 2026-12-17 | **HTTP 403 Cloudflare challenge** ("Just a moment...") to automated fetch; nflverse itself states PFR refuses automated fetches (`docs/done/REAL_NFL_HISTORY_PLAN.md`) | not usable directly; nflverse PFR releases are the usable proxy |
| Good GM (almart.in) | http://almart.in/good-gm/data/release-manifest.json | manifest `2026-08-01-v30-deep-maturity`; source pull 2026-07-30; 190 GMs, 209 GM-team career rows, drafts 1980–2025 | **no licence stated** in the manifest/data page as fetched; not ingested | documented as external comparator for GM hire/quality pending licence clarity |
| SportsDataverse data | `https://github.com/sportsdataverse/sportsdataverse-data` releases `espn_nfl_coach_tendencies` (2002–2026), `espn_nfl_coach_careers` (role always HC) | release 2026-09-29/30 | repo CC-BY-4.0 | independent ESPN-sourced HC tendencies/careers possible later; no coordinator histories |
| GitHub summary repos | `spatto12/NFLCoaches` (PFR-derived HC careers 1966–2023), `Isted/NFL-coach-data` (ESPN OC/DC rankings 2005+) | web search 2026-12-17 | no licence/terms stated; PFR-derived ones carry PFR terms | research-only leads; not ingested |
| Facility / cash ledgers | no open dataset found | 2026-12-17 | — | §4: REPORT_ONLY with proxy design |

**Verified absence:** the 25 nflverse-data releases cover play-by-play, stats, rosters, injuries, depth
charts, draft picks, contracts, officials, combine, trades, FTN charting, NGS and snap counts; there is
**no coaches/coordinators/GMs release**, and nflreadr's `R/` loader list has no staff loader
(`load_coaches` is not among the 25 loaders; `nflverse-pfr` only scrapes snap counts, advanced stats,
draft picks and combine). The 403 on Pro-Football-Reference blocks its coach pages directly.

---

## 1. Gap (a) — snapshot-origin entry seasons

**What was missing.** The long-horizon replay runs from a pc_save_reader snapshot and knows each player
only through `years_pro`. `engines/tuning/progression_fit.py` builds
`entry_season = first_replay_season − years_pro` (and generated rookies get their first top-of-roster
season); `progression_long.py` reports snapshot-origin players as A1/A2 `snapshot_origin` truncated and
excludes them from the primary drafted cohort. Seasons a player spent off-roster (practice squad,
missed years, late UDFA entry) are invisible, so the approximation is late by that many seasons.

**Real dataset built.** `tools/t35_entry_seasons.py build` reads the cached nflverse `players.csv`
(24,867 players, `rookie_season` populated for every row, 1974–2026), `draft_picks.csv` and roster
files, and writes `data/history/nfl_entry_seasons.csv` — 8,769 players whose last or rookie season is
≥2015 with columns `gsis_id, display_name, position, position_group, rookie_season, draft_year,
draft_round, draft_pick, draft_team, first_roster_season, last_season, status, entry_source`.
Every row's entry source is `rookie_season` in the 2026-12-17 release; `draft_year` and first roster
season are carried as cross-checks/fallbacks. 4,360 rows are drafted (round 1–7); `rookie_season` equals
`first_roster_season` for 7,527 of 8,128 players who appear in the cached 1999–2025 rosters (92.6% —
the rest are players whose rookie season predates the roster cache or who were drafted but never on a
season roster).

**Resolution against a real snapshot.** `python3 -m tools.t35_entry_seasons resolve <snapshot.json>`
links a snapshot's non-Draft/Created players through `engines/nfl_history/link.py` (`real_side` +
`match`, same evidence as the nfl_history loader) and compares the proxy with the real rookie season.
On `data/tuning/seasons/PROTORUNC/snapshot.json` (2026, 3,238 players; 2,848 non-Draft/Created):

- linked **2,709** (95.1%), fuzzy 11, ambiguous 2, unmatched 137;
- proxy `2026 − years_pro` equals real `rookie_season` for **2,303/2,709 (85.01%)**, within ±1 for
  **2,695 (99.48%)**, mean real−proxy **+0.109**;
- histogram: `−4: 2, −3: 2, −2: 5, −1: 41, 0: 2,303, +1: 351, +2: 5`;
- **9 players (0.33%)** miss ≥2 seasons before the snapshot (proxy later than reality); 41 more miss one;
  the 351 `+1` cases are mostly undrafted/late-entry players where nflverse `rookie_season` is one year
  after the Madden `season − years_pro` formula (so the raw proxy is one year early for them, not a
  missed-season case).

**Verdict.** Real, with one caveat: unmatched/ambiguous names (5% of snapshot) need review before the
replay could replace its proxy; the tool reports them and never guesses. For the 2026 snapshot the
existing proxy is already accurate for 99.5% within ±1, so this is a **correction table for the
snapshot-origin flag and the cohort semantics**, not a rewrite of the replay: T-36 can join the
resolver output in `resolve` mode or consume `nfl_entry_seasons.csv` directly.

---

## 2. Gap (b) — own-position snap-count "started" metric

**What was missing.** JR's real definition (2026-11-10, `TUNING_ACCEPTANCE_THRESHOLDS.md` A6): a started
season has **8+ games started at the player's own position** (depth 1 in his own position slot on the
weekly depth chart for a game he played). The replay has no depth charts; its proxy P1/P2
(`LONG_HORIZON_PROGRESSION_FIT_PLAN` §2.2) uses top-of-coarse-group starters (REC lumps WR+TE; FRONT
lumps DL+LB). Public nflverse depth_charts changed schema between 2024 and 2025, and the old PFR
depth-chart files are weekly snapshots of varying provenance, so the durable public signal is the
weekly PFR snap counts (2012–2026; 2015–2025 cached).

**Real dataset built.** `tools/t35_started_proxy.py build` reads the 11 cached
`nflverse_snap_counts_2015..2025.csv` files (264,775 REG rows, 6,315 players) and builds:

- **P1 (primary):** for each team-game, a player's side snaps (`offense_snaps` or `defense_snaps`,
  whichever he played) ÷ the team's maximum snaps on that side in that game ≥ **0.50** ⇒ he started that
  game at his own position (the snap row carries his position). A season is started with **≥8** such
  regular-season games. This is position-pure (own snap row) and threshold-simple.
- **P2 (sensitivity):** own-position slot replay — rank players inside (`game_id`, team, side, exact
  position code) by side snaps and count the top `SLOTS[position]` as starters when also ≥35% of team
  side snaps (`SLOTS`: QB 1, RB/FB/HB 1, WR 2, TE 1, T 2, G 2, C 1, OL 1; DE 2, DT 2, NT 1, LB 3,
  CB 2, FS 1, SS 1, S 1, OLB 2, ILB 2).

**Calibration against PFR's own `seasons_started`** (drafted classes 2015–2021, n=1,786, 1,625 with snap
rows; target share by round from `draft_picks`, identical to the A6 target table):

| Measure | P1 share ≥50% | P2 slot replay |
|---|---:|---:|
| exact season count | 69.0% | 69.8% |
| within ±1 season | 91.1% | 91.4% |
| mean target − proxy | −0.13 | +0.12 |
| correlation | 0.944 | 0.942 |

By round, target share with 2+ started seasons vs P1 vs P2: R1 84.8% / 87.0% / 84.3%; R2 64.7% / 69.6% /
62.9%; R3 48.5% / 48.5% / 47.4%; R4 33.7% / 35.6% / 32.6%; R5 31.0% / 27.6% / 23.4%; R6 15.1% / 16.1% /
14.0%; R7 10.9% / 10.9% / 9.0%. **P1 is within 4 points of target on every round** (P2 within 7).
Committed: `data/history/nfl_started_proxy_2015_2025.csv` (per drafted player, target + P1/P2 proxy,
started games, games with snap) and `data/history/t35_started_proxy_by_round.csv`.

**Verdict.** Real derived metric with a stated residual: P1 is a snap-share definition, not literal
depth-chart depth-1 (a 50%-snap platoon player counts; 162 of 1,786 drafted players have no snap row,
mostly late-round/never-played). It replaces the coarse-group proxy for A6 comparability while keeping
the target column so T-36 can show both. Depth charts remain an optional second source for 2015–2024
(old schema) and 2025+ (new schema); the schema break is documented, not silently normalized.

---

## 3. Gap (c) — coordinator / GM / head-coach tenures and hire outcomes

**What was missing (D3, P5 `owner_hiring` / `coaching_tree_hiring`):** no real-NFL table of HC, OC, DC
and GM hires/tenures or hire-quality outcomes; PFR coach pages are 403; nflverse carries only
`home_coach`/`away_coach` on games.

**Real datasets built.**

1. **Head coaches (exact, offline).** `tools/t35_hc_tenures.py build` reads cached `games.csv`
   1999–2025 and writes `nfl_hc_team_seasons_1999_2025.csv` (one row per season × team × coach with
   games, W-L-T, first/last week, mid-season change flag; 904 rows) and
   `nfl_hc_tenures_1999_2025.csv` (one row per contiguous team-coach stint; 248 stints, 173 coaches;
   regular-season and playoff W-L, championships, start/end week, mid-season start/end, prior HC
   stints, retread flag, tenure index, first-2-season win%, playoff seasons). The A3 cross-check
   reproduces `data/tuning/decision_targets.json` between-season and mid-season change counts exactly
   for every season 2015–2025 (`between_seasons_match: true`, `midseason_match: true`).
   Headline numbers (hires 2000–2025 excluding the 1999 initial staff): **217 hires**, **75 retreads
   (34.6%)**, 142 first-time HCs; median completed tenure 3.0 seasons; mean first-2-season win% 0.4195
   retreads vs 0.4329 first-timers; mean stint length 3.0 vs 3.90 seasons.

2. **Coordinators and GMs (public Wikipedia staff tables, CC BY-SA 4.0).**
   `tools/t35_wiki_staff.py fetch` queried the MediaWiki API for all 32 franchises × 2015–2025
   (352 team-season pages, redirects=1, 9 batch calls, ~0.5 s spacing, named UA) and cached raw
   wikitext (32,987,401 bytes) under git-ignored `data/history/.cache/wiki/wiki_staff_pages.json`
   with revision ids/timestamps. `build` parses the `{{NFL final staff}}` template (and the one
   article — 2015 Jets — that uses a `==Staff==` table) into `data/history/nfl_staff_2015_2025.csv`:
   **1,409 role rows** across 352 team-seasons, each row carrying source article, revision id,
   revision timestamp and `oldid` URL (CC BY-SA attribution). `nfl_staff_tenures_2015_2025.csv`
   groups observations into **550 contiguous role stints** with prior-stint count, new-hire flag,
   same-team OC/DC→HC internal promotion and prior HC experience.

   Coverage per season (teams with a named role): HC **32/32 every season**; GM 29–31/32 (teams
   without a GM title — e.g. Cincinnati lists no general manager; owner-run front offices); OC 28–32
   (a few clubs list no coordinator or list an interim inside position-coach lines); DC 29–32.
   Distinct names: GM 74, HC 104, OC 127, DC 109. New hires 2016–2025 (first observed season 2015 is
   not counted as hires): **GM 50, HC 90, OC 150, DC 130**; HC retread share 23.3%, internal
   OC/DC→HC promotion share 13.3%, OC→HC same-team/prior share 17.8%; completed HC stint median 2.0
   seasons in-window (window truncates 2015 starts). These are **season-level observations**, not
   mid-season date-stamped transactions; a coordinator fired/replaced mid-season is usually captured
   only if the article lists both names under the coordinator role (limitation stated for T-36).

3. **Hire-quality outcome proxies.** A real hire-quality metric does not exist publicly as an audited
   coach/GM value; PFR `w_av` is player-only. What is now datable from the built tables: tenure
   length, retread status, first-2-season win% and playoff seasons for HC stints; OC/DC→HC promotion
   and unit/team results; GM tenure length and playoff appearances (GM table joined to
   `nfl_hc_tenures`/games team wins if an engine wants it). The Good GM site publishes a Bayesian
   GM-skill θ release (190 GMs, 1980–2025) but **states no licence** in its manifest/data page as
   fetched, so it is documented and not ingested; a licence clarification from JR could turn it into a
   calibration comparator, not a gate.

**Verdict.** HC tenures/outcomes and the A3 numbers are **real and exact**; coordinator/GM
tenures are **real public-season observations** with attributed Wikipedia revisions and stated
coverage gaps; **hire quality** is a **composite outcome proxy** (tenure/win%/retread/promotion), not
a validated coach-value score — report it, do not gate on it until JR accepts the proxy definition.

---

## 4. Gap (d) — contracts, cash, cap and facility-ledger proxies

**What exists publicly.** The nflverse `contracts` release publishes OverTheCap's
`historical_contracts.parquet` ("Historical Contract Data from OverTheCap.com", release timestamp
2026-12-17 02:01:34 EST, 54,298 contract records, 11,083 players). Each record has contract-level
terms (`year_signed`, `value`, `apy`, `guaranteed`, `apy_cap_pct`, inflated values) and nested
`season_history` (per league year: `base_salary`, `prorated_bonus`, `option_bonus`, `roster_bonus`,
`guaranteed_salary`, `cap_number`, `cap_percent`, `cash_paid`, workout/per-game/other bonus) and
`contract_history` (contract events with `contract_type`, `status`, `year_signed`, `yrs`, `total`,
`apy`, `guarantees`).

**Built.** `tools/t35_contracts_cash.py` (`fetch` downloads the parquet + timestamp to the git-ignored
cache; `build` runs with `.venv/bin/python` because pyarrow is not in system Python):

- flattens `season_history` for 2015–2025 and deduplicates on (season, team, player key), leaving
  **27,839 unique player-team-seasons** (174,012 duplicate rows dropped; **0 conflicting keys** after
  keying by player — duplicate rows in OTC's parquet repeat the same season values across contract
  records);
- writes `data/history/nfl_team_cash_cap_2015_2025.csv` (352 team-seasons: players, `cap_musd`,
  `cash_musd`, `cash_to_cap`, median `implied_cap_musd = cap_number / cap_percent`,
  `official_cap_musd`, cap share of official cap, cash ratio to official cap);
- writes `data/history/nfl_contracts_by_type_2015_2025.csv` (106 rows: `year_signed`, `contract_type`,
  n, total value, median APY, p90 APY, total guaranteed; Practice excluded from this summary) from
  **28,380 deduplicated contract events** (2015–2025), including **811 Extension events** (by
  season: 2015 62, 2016 81, 2017 65, 2018 70, 2019 94, 2020 63, 2021 56, 2022 63, 2023 65, 2024 94,
  2025 98);
- validates coverage against the NFL official cap (`OFFICIAL_CAP` in the tool from
  operations.nfl.com): 2015–2025 implied cap (median of cap/cap_percent) is within ~1–4% of the
  official cap each season (e.g. 2024 implied **$257.9M** vs official **$255.4M**; 2025 **$285.5M**
  vs **$279.2M**), while summed team cap is **79–89%** of 32× the official cap — i.e. OTC's tracked
  contracts cover most, not all, of the cap (missing practice-squad/off-roster/dead-money items);
  mean team cash-to-cap is **1.11–1.28** across 2015–2025, consistent with cash front-loading vs the
  cap accounting.

**What is real vs approximation.**

- `cap_number`, `cap_percent` and `cash_paid` are **real OTC contract-accounting fields**; `cash_paid`
  is contract cash (bonus + salary), **not** audited club cash flow, and the team totals are **coverage
  sums** (~80–90% of cap), not complete club ledgers. Use ratios/cross-team comparisons with the
  coverage column printed.
- **Licensing flag (needs JR awareness):** OverTheCap's own terms page (fetched 2026-12-17) claims
  ownership and prohibits systematic retrieval and redistribution of OTC content without written
  consent. The nflverse release republishes it under the nflverse-data repository's CC-BY-4.0 licence,
  and nflverse's own licensing note warns that some releases credit third parties. We keep the raw
  parquet in git-ignored cache and commit only **derived aggregate tables** with attribution; if Mu
  ever redistributes outside this repo, JR/legal should confirm the OTC terms position.
- **Facility ledger: no public dataset exists.** Stadium construction is lumpy public finance
  (subsidy trackers such as Good Jobs First's megadeals database and Brookings' stadium-deal papers),
  and team facility upgrades (weight rooms, practice complexes, HQ renovations) appear only as
  dated news/press releases with inconsistent scope. Nothing to ingest without curation. Proposed
  proxy (in the build plan): a hand-curated, dated, source-URL-backed facility/infrastructure ledger
  per team-season (binary/qualitative upgrade events + reported $M where public), used only as a
  **REPORT_ONLY** covariate, never a gate; `owner_spending` keeps the cash-to-cap ratio from the built
  table as its measurable Mu/real comparator.

---

## 5. What T-36 can consume now (dataset handoff)

| T-36 need (P5_REPORT_READINESS) | Consume | Type |
|---|---|---|
| `owner_hiring` / `coaching_tree_hiring`: hire source, retread, coordinator→HC, GM/coordinator observations | `data/history/nfl_hc_tenures_1999_2025.csv`, `nfl_staff_2015_2025.csv`, `nfl_staff_tenures_2015_2025.csv` | real HC exact; coordinator/GM public observations; hire-quality proxies labelled as proxies |
| `owner_spending`: real cash-to-cap | `data/history/nfl_team_cash_cap_2015_2025.csv` (team-season `cash_to_cap`, `cash_ratio_official`, coverage caveat); facility ledger marked unavailable/REPORT_ONLY | real OTC contract data (coverage ~80–90%, licensing flag) |
| `contracts_ambition` / `contracts_relationships`: FA band / extension counts context | `nfl_contracts_by_type_2015_2025.csv` (Extension counts, APY distribution) — **does not** contain FA offer accept/reject or holdout bands (no public offer log) | proxy/context only; D1/D2 remain open |
| A6 `draft_by_round` real started target and snapshot-origin correction | `nfl_started_proxy_2015_2025.csv`, `t35_started_proxy_by_round.csv`, `nfl_entry_seasons.csv` + `tools.t35_entry_seasons resolve` | real derived proxy (calibrated) + real entry seasons |
| A7 games appeared in (already built by M-5064) | unchanged: `nflverse_snap_counts_<season>` via `decision_targets.py`; this work uses the same cache and adds started metric | real |

No P5 schema or comparator file was touched; `p5-gaps-closure` owns those. Data files live under
`data/history/` (committed, same convention as `nfl_careers_through_2025.csv` / `nfl_awards_*`) and raw
bulk under `data/history/.cache/` (git-ignored).

---

## 6. Residual gaps and honest limits

1. **FA offer acceptance band (D1) and holdout/trade-request band (D2)** have no public offer log; the
   contracts release gives signed terms only. Remain REPORT_ONLY until a curated or derived proxy is
   accepted by JR.
2. **Coordinator/GM mid-season timing** in Wikipedia team-season pages is season-level; the 2026
   season pages are incomplete/absent as of 2026-12-17, so the staff table stops at 2025.
3. **GM title coverage** is ~30/32 teams per season (real differences in how clubs name the role),
   not a parser failure; document the missing clubs or add a hand-kept override CSV.
4. **Own-position started** is a snap-share/slot proxy rather than literal depth-chart depth-1; P1
   matches PFR `seasons_started` within ±1 for 91% of drafted 2015–2021 players. A second source
   (depth charts old/new schemas) is optional validation, not required.
5. **Contracts** are OTC-derived aggregates with ~80–90% cap coverage and the OTC terms flag above;
   `cash_paid` is not audited club cash.
6. **No facility ledger** exists publicly; only a curated event proxy is feasible.
7. **Entry-season linking** leaves 137 unmatched and 2 ambiguous snapshot players in PROTORUNC 2026
   (review list is in `verify_output/t35/entry_seasons_resolve.csv`); the tool never guesses.

Decisions requested from JR are collected in `docs/not_started/T35_DATA_BUILD_PLAN.md` §7.
