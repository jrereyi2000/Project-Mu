# `data/history/` licence and attribution notes

This file records the source, attribution and redistribution terms for the derived real-NFL tables
under `data/history/`. Raw downloads stay in git-ignored `data/history/.cache/`.

## Wikipedia staff observations (CC BY-SA 4.0)

Files: `nfl_staff_2015_2025.csv`, `nfl_staff_tenures_2015_2025.csv` (derived), and the
`source_url` citations in `nfl_hc_interim_overrides.csv`.

- Source: English Wikipedia team-season articles (`{{NFL final staff}}` tables), fetched via the
  MediaWiki API on 2026-12-17 and cached under `data/history/.cache/wiki/`.
- Licence: **CC BY-SA 4.0** — https://creativecommons.org/licenses/by-sa/4.0/
- Attribution: every role row carries `source_title`, `revision_id`, `revision_timestamp` and the
  `oldid` `source_url`. Extracted facts (names, roles) are recorded; no Wikipedia prose is
  redistributed.
- Share-alike: to the extent a redistributed table is a derivative of the Wikipedia text, it must
  stay under **CC BY-SA 4.0**, keep attribution and indicate changes. Keep this notice beside any
  copied table or report that quotes the staff/tenure rows.
- The Wikipedia fetch User-Agent is generic (`project-mu-t35-research/1.0 (offline research tool)`)
  unless `MU_WIKI_USER_AGENT` is set; no personal contact or GitHub handle is embedded.

## nflverse-derived tables (CC-BY-4.0)

Files: `nfl_entry_seasons.csv`, `nfl_started_proxy_2015_2025.csv`,
`t35_started_proxy_by_round.csv`, `nfl_hc_tenures_1999_2025.csv`,
`nfl_hc_team_seasons_1999_2025.csv`, `nfl_hc_pre1999_seed.csv`.

- Source: nflverse-data releases (players, draft_picks, rosters, schedules/games), cached under
  `data/history/.cache/`; repository licence **CC-BY-4.0**
  (https://github.com/nflverse/nflverse-data/blob/main/LICENSE.md), with attribution to nflverse.
- PFR-sourced releases/columns: `snap_counts` ("provided by Pro Football Reference", redistributed by
  nflverse-pfr, a GPL-3.0 repository wrapping PFR data) and PFR career columns in `draft_picks`
  (including `seasons_started`) keep their upstream Pro Football Reference / nflverse-pfr terms;
  only derived aggregates/metrics are committed, never raw snap rows.
- `nfl_hc_pre1999_seed.csv` is a small hand-curated list of pre-1999 HC careers with Wikipedia coach
  page URLs (facts; CC BY-SA 4.0 attribution via the URL).

## OverTheCap via nflverse contracts (upstream OTC terms flagged)

Files: `nfl_team_cash_cap_2015_2025.csv`, `nfl_contracts_by_type_2015_2025.csv`.

- Source: nflverse-data release `contracts/historical_contracts.parquet` — "Historical Contract
  Data from OverTheCap.com" — republished by nflverse under the nflverse-data repository CC-BY-4.0,
  but **OverTheCap owns the underlying data** and its terms
  (https://overthecap.com/terms-and-conditions, fetched 2026-12-17) prohibit systematic retrieval
  and redistribution without written consent.
- Only derived aggregates are committed; the raw parquet stays git-ignored.
- **Do not push this repository public or redistribute these aggregates outside the private repo
  without JR's ruling on the OTC terms.** This is a JR decision, recorded as Q3 in
  `docs/not_started/T35_DATA_BUILD_PLAN.md` §7 and U7.

## NFL official salary cap

`OFFICIAL_CAP` in `tools/t35_contracts_cash.py` records the public NFL Football Operations salary
cap reference values (https://operations.nfl.com/calendar-events/nfl-free-agency/nfl-salary-cap,
accessed 2026-12-17; public reference facts, no open licence).
