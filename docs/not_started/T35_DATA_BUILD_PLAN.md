# T-35 data build plan — fill the real-NFL gaps and hand them to T-36

**Status:** `not_started` remainder; **wave 0 (data build) landed 2026-12-17** by `deepseek-v4.1-flash`
(`t35-data-gaps`, HANDOFF M-5327, JR's 2026-12-16 T-35 decision), **audit-fixed 2026-12-17**
(`fix-t35-datagaps`, HANDOFF M-5485 / verdict M-5388 on `4e232feb`). Research and numbers:
`docs/reference/T35_DATA_GAPS_RESEARCH.md`. Offline/data-only: no canonical DB writes, no PC/Madden,
no paid API, no edits to P5 schema/migration/comparator files (owned by `p5-gaps-closure` / T-36).
**OTC publication terms remain a JR decision: do not push the repo public or redistribute OTC-derived
aggregates outside the private repo without JR's ruling;** see `data/history/LICENSES.md`.

## 1. What already landed (wave 0, do not redo; audit fixes included)

| Unit | Tool / command | Committed data | Tests |
|---|---|---|---|
| entry seasons | `python3 -m tools.t35_entry_seasons build` / `resolve <snapshot.json>` | `data/history/nfl_entry_seasons.csv` (8,769 players) | `tests/test_t35_data_gaps.py` |
| own-position started proxy | `python3 -m tools.t35_started_proxy build` | `nfl_started_proxy_2015_2025.csv` (2,821 drafted players), `t35_started_proxy_by_round.csv` | same |
| HC tenures/outcomes | `python3 -m tools.t35_hc_tenures build` | `nfl_hc_tenures_1999_2025.csv` (254 stints), `nfl_hc_team_seasons_1999_2025.csv` (913 rows), curated `nfl_hc_interim_overrides.csv` (10 rows), `nfl_hc_pre1999_seed.csv` (6 rows) | same |
| GM/HC/OC/DC staff observations | `python3 -m tools.t35_wiki_staff fetch` then `build` | `nfl_staff_2015_2025.csv` (1,399 rows with revision ids/URLs + `interim` flag), `nfl_staff_tenures_2015_2025.csv` (550 stints) | same |
| contracts/cash/cap aggregates | `.venv/bin/python -m tools.t35_contracts_cash fetch` then `build` | `nfl_team_cash_cap_2015_2025.csv` (352 rows, nflverse team abbreviations), `nfl_contracts_by_type_2015_2025.csv` (106 rows) | same |

Raw downloads live in git-ignored `data/history/.cache/` (`wiki/wiki_staff_pages.json`, contracts parquet,
nflverse CSVs). Reports are in git-ignored `verify_output/t35/`. All 14 tests pass offline
(`pytest tests/test_t35_data_gaps.py`; synthetic fixtures + real-wikitext golden snippets; no network,
DB or PC). Licence/attribution notes are in `data/history/LICENSES.md`.

**Known pre-existing A3 issue (not T-35 code):** `engines/tuning/decision_targets.py` computes its
mid-season `coach_changes` target from the same stale nflverse `games.csv` coach columns, so the A3
mid-season target is undercounted (M-5388 F2). T-36 must not rely on it as-is; a separate HANDOFF/owner
handles that engine target.

## 2. Scope and boundaries

- **T-35 owns:** external data collection/extraction scripts (`tools/t35_*.py`), cache/fetch docs,
  committed derived data under `data/history/`, licence/attribution notes, tests with fixtures.
- **`p5-gaps-closure` / T-36 owns:** P5 schema/migrations, `engines/tuning/feature_compare.py`,
  comparators/readers, shadow observability, `db/init_db.sql`, `pipeline/league_office*.py`. T-35 does
  not edit those. Integration happens by T-36 reading the committed CSVs (no schema change required for
  the start; see U1).
- **No schema needed for wave 0 data:** all new outputs are flat committed `data/history/*.csv` files,
  not tables. If T-36 wants them in a database later, that migration is `p5-gaps-closure`'s unit.

## 3. Remaining units

### U1 — T-36 consumes the wave-0 datasets (owner: `p5-gaps-closure`/T-36, interface from T-35)

Read the committed tables in the existing report/compare layer (no migration):

- `feature_readers_owners.py` / `feature_compare.py`:
  - `owner_hiring`: hire source counts from `nfl_staff_2015_2025.csv` (role HC/OC/DC/GM by season),
    retread share from `nfl_staff_tenures_2015_2025.csv` (`hc_experience`), internal promotion share
    (`internal_promotion`), GM tier/tenure counts; print the real baseline beside the Mu season.
  - `owner_spending`: real cash-to-cap baseline from `nfl_team_cash_cap_2015_2025.csv`
    (`cash_to_cap`, `cash_ratio_official`, `cap_share_official` coverage caveat) beside Mu's
    `owner_cash_ledgers ÷ team_cap_seasons`; facility ledger stays REPORT_ONLY until U5/JR.
  - `coaching_tree_hiring`: coordinator→HC rate from staff tenures; tree edge remains T-36's column work.
  - `contracts_ambition` / `contracts_relationships`: extension counts/APY context from
    `nfl_contracts_by_type_2015_2025.csv`; the FA acceptance band stays REPORT_ONLY (no public offer log).
- `decision_compare`/A6 reads `nfl_started_proxy_2015_2025.csv` (`proxy_seasons_started_p1`) for the
  own-position baseline; A7 remains on snap-count games (already built by M-5064).
- Entry seasons: optional resolver call or direct join to `nfl_entry_seasons.csv` for snapshot-origin
  cohort flags; keep the replay proxy default until JR decides (Q1/Q6).

**Acceptance:** a feature-report/summary row cites the committed CSV path and prints `NOT_MEASURED`/
`REPORT_ONLY` where the data is only a proxy (hire quality, FA band, facility). No new P5 schema needed.

**Size:** S–M, owned by the P5 session; no T-35 file edit unless format clarification is requested.

### U2 — Depth-chart cross-check for the started metric (T-35, S)

Use nflverse `depth_charts_2015..2024` (old schema: `season, club_code, week, game_type, depth_team,
formation, position, depth_position, gsis_id`) and 2025+ (new schema: `dt, team, gsis_id, pos_grp,
pos_abbr, pos_slot, pos_rank`) to compute an independent depth-1-at-own-position started season and
report P1/P2 agreement. Read cached parquet under `data/history/.cache/`, keep raw ignored, add a
`verify_output/t35/started_proxy_depthcheck.md` report; only extend `tools/t35_started_proxy.py` if it
adds a stable `--depth-check` flag. Tests with synthetic rows for both schemas. Licence note: nflverse
depth_charts is from FantasyPros/PFR sources — check release attribution before committing any
non-aggregate rows; the cross-check stays a report.

### U3 — Staff coverage and window extension (T-35, M)

- Fetch Wikipedia team-seasons 2000–2014 (15 seasons × 32 = 480 pages, same batch API/UA/delay) if JR
  wants a long tenure window; keeps raw cache ignored and revision ids in the derived CSV.
- Add a hand-kept `data/history/nfl_staff_overrides.csv` (`season,team,role,name,note,source_url`) for
  the ~2 teams/season without a named GM title and for missing OC/DC listings; documented in the report.
- Mid-season coordinator changes: parse `==Staff==`/transactions prose only if a clean structured
  pattern holds; otherwise record limitation in the report (do not guess).

### U4 — Hire-quality outcome proxy table (T-35, M, report-only)

Join `nfl_staff_tenures_2015_2025.csv` to cached `games.csv` (and team season points/ranks from
`stats_team` if cached) to emit `data/history/nfl_staff_hire_outcomes_2015_2025.csv`: for each hire —
tenure length, first-2-season team win pct, playoff appearances, for OC/DC the team's offensive/defensive
points rank in first season vs prior season, for HC the retread/internal flag. This is a **composite
outcome proxy, not an audited coach/GM value**; keep report-only. If JR licenses the Good GM θ release
(190 GMs, 1980–2025; currently no licence stated), add it as an optional comparator column with source
attribution.

### U5 — Facility/infrastructure proxy (T-35, M curation + decision, default REPORT_ONLY)

No public bulk facility ledger exists. Options for JR:
(a) keep facility spend REPORT_ONLY and use only cash-to-cap (wave 0); or
(b) curate `data/history/nfl_facility_events_2015_2025.csv` with one row per public
stadium/practice-facility/HQ investment event: `season, team, kind (stadium/practice/hq), amount_musd
(nullable), announced_date, status, source_url, note`, sourced from team/league press releases and
public subsidy trackers (e.g. Good Jobs First megadeals, Brookings stadium papers; cite dates/URLs).
Then define a simple `facility_events_per_season`/`reported_amount_musd` proxy, report-only. Risk:
inconsistent public disclosure; never gate on it.

### U6 — FA band / holdout proxy research (T-35, M, research only)

Contracts give signed deals/extensions; no public offer acceptance log. Research/define one of:
(a) keep D1/D2 REPORT_ONLY (recommended until JR names a definition); (b) build a proxy table from
OTC extension counts + APY distribution (top-of-market share, extension rate per team-season) and label
it a proxy; (c) curate a small trade-request/holdout event table from dated public news (low volume,
hand-kept, sources). Do not add an opaque band without JR's definition (the trades-window precedent in
`TUNING_ACCEPTANCE_THRESHOLDS.md` §0.1).

### U7 — Refresh and licensing ritual (T-35, S, ongoing)

- Re-run each tool's `fetch` (nflverse cache / Wikipedia / contracts) and `build` periodically; record
  fetched_at and revision ids (already in outputs/manifests).
- **Licensing flag for JR:** OTC terms prohibit systematic retrieval/redistribution without consent
  (https://overthecap.com/terms-and-conditions, fetched 2026-12-17); our committed files are derived
  aggregates, raw parquet stays git-ignored. **Do not push this repository public or redistribute
  OTC-derived aggregates outside the private repo without JR's ruling.** See
  `data/history/LICENSES.md`.
- Wikipedia rows retain CC BY-SA 4.0 source URL/revision id/timestamp; keep the attribution and
  share-alike notice in `data/history/LICENSES.md` beside the staff CSVs and in any report that
  quotes the staff tables.
- Do not commit raw cache; keep `data/history/.cache/` ignored.
- Wikipedia `fetch` uses a generic User-Agent (`project-mu-t35-research/1.0 (offline research tool)`)
  or `MU_WIKI_USER_AGENT`; no personal handle is embedded.

## 4. Waves

- **Wave 0 (done, 2026-12-17; audit-fixed 2026-12-17):** entry seasons, started proxy, HC tenures,
  Wikipedia staff tenures, contracts/cash aggregates, tool docs, tests, `PROJECT_SPEC.md` update,
  research report, `data/history/LICENSES.md`, curated HC overrides/seed.
- **Wave 1 (after JR clears Q1–Q3, ~1 session):** U1 integration in the P5/T-36 reader files (owned by
  `p5-gaps-closure` or the next builder); U2 depth-chart cross-check; U3 overrides/extension if wanted.
- **Wave 2 (after JR clears Q4–Q5, ~1 session):** U4 hire-outcome table; U5 facility curation if
  chosen; U6 FA-band proxy if a definition is chosen. Everything report-only unless JR turns a proxy
  into a gate.

## 5. Tests and checks

- Existing: `pytest tests/test_t35_data_gaps.py` (14 tests, synthetic fixtures + real-wikitext golden
  snippets, no network/DB/PC).
- Rebuild commands (from repo root):
  - `python3 -m tools.t35_entry_seasons build && python3 -m tools.t35_entry_seasons resolve data/tuning/seasons/PROTORUNC/snapshot.json`
  - `python3 -m tools.t35_started_proxy build`
  - `python3 -m tools.t35_hc_tenures build`
  - `python3 -m tools.t35_wiki_staff build` (after fetch; cache present)
  - `.venv/bin/python -m tools.t35_contracts_cash build` (pyarrow in repo `.venv`; committed CSVs let
    consumers skip pyarrow)
- Offline-only test rule: new tests must use fixtures/monkeypatch, never touch network or a database.

## 6. Risks

| Risk | Mitigation |
|---|---|
| OTC terms conflict with committing even derived aggregates | keep raw cache ignored, commit only aggregates + attribution; Q3 asks JR; mark source in every file/report |
| PFR/snap-count licence (nflverse-pfr GPL-3.0 repo wrapping PFR data) | raw cache ignored; committed rows are derived metrics, attribution to PFR/nflverse; not raw snap rows |
| Wikipedia drift / missing 2026 pages | revision ids/timestamps stored per row; cache raw; U3 overrides; season-level limitation stated |
| Snapshot unmatched names (137 in PROTORUNC) | resolver reports misses, never guesses; review list in report; keep replay proxy default until JR |
| Pyarrow only in `.venv`, not system python | contracts `build` documented with `.venv/bin/python`; tests use pure functions; committed CSVs are plain |
| Proxy mistaken for a gate | every report labels real vs proxy; hire quality/FA band/facility stay `REPORT_ONLY` until JR |
| Cross-session file conflicts | T-35 owns only new `t35_*` files + `data/history/nfl_*` datasets + its docs/spec hunk; P5 schema/comparators untouched |

## 7. Decisions for JR

1. **Started proxy definition:** accept **P1** (snap-share ≥50% of team side snaps, ≥8
   REG games = started season; calibrated 69.4% exact / 91.9% within ±1 vs PFR `seasons_started`,
   K/P/LS excluded) for A6
   and T-36 comparisons, or prefer P2 slot replay? (P1 has better round-5 fit; P2 is closer to a
   literal position-slot ranking.)
2. **Staff data scope:** accept Wikipedia season-level GM/HC/OC/DC observations 2015–2025 (HC 32/32;
   GM ~30/32; OC/DC 28–32) with revision attribution, or extend to 2000–2025 (U3) and/or add
   hand-kept overrides?
3. **OTC contracts licensing:** keep derived cash/cap/contract aggregates in the repo with attribution
   (current state), or keep them local-only until OTC permission / a written policy is confirmed?
4. **Hire quality:** accept a report-only outcome proxy (tenure, first-2-season win%, retread,
   coordinator→HC promotion, unit rank change; U4), and/or pursue a licence for Good GM θ (no licence
   stated as fetched)?
5. **Facility ledger:** keep facility spending REPORT_ONLY with no dataset (recommended) or approve a
   hand-curated event proxy (U5)?
6. **T-36 consumption:** confirm `p5-gaps-closure` (or its successor) should wire the committed CSVs
   into `feature_compare`/`decision_compare` under U1 with no schema change; the entry-season resolver
   can be integrated or left as a report until JR wants snapshot-origin cohorts reclassified. T-36 must
   not rely on the pre-existing undercounted A3 mid-season target (M-5388 F2; separate owner).

## 8. Spec changes

Wave 0 updated `PROJECT_SPEC.md` §1.1 repository layout/data/history/tools entries (and the tuning
data-gap note) to name the new T-35 tools, CSVs and docs. Wave 1–2 updates: add U1 reader paths when
T-36 consumes the CSVs, and any new U3/U4/U5 committed files; no table/schema change is planned.
