# P7-05 seed verification pre-flight

**Check:** [`CLOSE_OUT_CHECKLIST.md`](../CLOSE_OUT_CHECKLIST.md) P7-05 — *Seed verification: 32 team owners, 96
coach profiles re-seated to the 2026 staffs, 32 GMs, the full player lifecycle inventory, `nfl_history` 1999–2025
loaded, `personality.features show` all `active`.* Done when: a written pre-flight checklist passes.

**Built 2026-12-16** by `closeout-preflight` (`deepseek-v4.1-flash`, HANDOFF M-5099): the read-only verifier
`tools/seed_verify.py` and this written checklist. It is **not yet run on the canonical franchise database** —
that database does not exist until P7-03 creates it (`CAREER-MUBASE`/`CAREER-MU2026` exist; `madden_mu2026` is
the rehearsal database). Run it once P7-03 has created the canonical franchise and its seed steps have run, before
P7-06 starts week 1.

## Usage

```bash
# from the repo root (use the repo venv python; psycopg is imported lazily by the CLI only)
.venv/bin/python -m tools.seed_verify \
  --dsn "host=localhost dbname=<canonical_franchise_db> user=postgres password=postgres" \
  [--season 2026] [--json] [--out report.json]
```

- `--dsn` is the franchise database (or `DATABASE_URL` if the flag is omitted). `madden`, `madden_2036`,
  `postgres`, `template0` and `template1` are refused with exit 2.
- The connection is opened **read-only** (`conn.read_only = True`); every statement is a `SELECT` and the
  transaction is rolled back. The tool never writes.
- `--season` defaults to `2026` (the staff season P7-05 names).
- `--json` prints the JSON report (`schema: mu-seed-verification-v1`); `--out` writes it to a file too.
- Exit codes: **0** every check passes (P7-05 passes); **1** one or more checks failed (the report names each
  failed check with expected vs actual); **2** bad request, refused database, or connection/query error.
- Tests: `tests/test_seed_verify.py` (9 offline tests over a fake cursor built from the real approved profile
  files: pass case, every failure class, CLI exit codes, JSON/out, refused databases).

## The written pre-flight checklist

Each of the six sections must report **PASS** (exit 0). The expected values and the source of each check:

| # | Section | What the verifier checks | Pass when | Where the seed data comes from / how to fix a FAIL |
|---|---|---|---|---|
| 1 | **owners** — 32 team owners | (a) 32 `teams` rows; (b) the 32 approved `owner-profile-v2` files in `newsroom/config/owner_personas/` cover the 32 teams and their names match `owner_personas.OWNERS_DATA`; (c) `team_owners` has one active row per team for the season (`start_season <= 2026` and `end_season` null or `>= 2026`), named and keyed `owner:<TEAM>` like the approved profile. | 32 teams; 32 approved profiles; 32 active rows (one per team, no duplicates or extras); every row's `owner_name`/`profile_key` matches. | Owned in Project Mu only (JR 2026-11-19), never the save: `python3 -m tools.personality_inventory owners --season 2026 --dsn <dsn>` seeds `team_owners` from `OWNERS_DATA` (32 approved profiles since 2026-11-07). |
| 2 | **coaches** — 96 coach profiles re-seated to the 2026 staffs | (a) 96 approved `coach-profile-v2` files in `newsroom/config/coach_personas/` (32 HC, 32 OC, 32 DC; no duplicate team/role seat; keys `coach:<TEAM>:<ROLE>`); (b) every file's `seed_ref` resolves to a 2026 seat — HC via `coaches` + open/2026 `coach_tenures`, OC/DC via `coordinators` + open/2026 `coordinator_tenures`; (c) the database holds exactly 32 head-coach seats (one per team) and 64 coordinator seats (32 OC + 32 DC, one per team and role). | 96 approved profiles; **96/96 resolved**, 0 unresolved; 32 HC seats over 32 teams; 64 coordinator seats (32 OC, 32 DC) over 32 teams. | Files were re-seated to the 2026 staffs 2026-11-06 and all approved by JR (v2, 2026-11-07). `python3 -m tools.personality_inventory staff --coaches --season 2026 --dsn <dsn> --dry-run` lists unresolved seats; a missing seat is a seed gap in `coaches`/`coordinators` or the save staff. |
| 3 | **gms** — 32 GMs | (a) `gm_profiles` has one open tenure (`end_season IS NULL`) per team (32 rows); (b) `gm_team_seasons` has 32 rows for the season, each pointing at that team's open GM. | 32 open GM tenures covering all 32 teams (no missing/extra/duplicate teams); 32 season rows pointing at the open GM of the same team. | `seed_clean_db`/`engines.gm_personas` seeds one GM per team (32); `ensure_team_seasons` writes `gm_team_seasons`. A missing GM or season row is a seed failure, not a warning. |
| 4 | **lifecycle** — full player lifecycle inventory | (a) exactly one `persona_lifecycle_universes` row, for `league_state.madden_league_id`; (b) every `players` row has an open `db-player` binding (`valid_to IS NULL`) and that binding's lifecycle person is `ready`; (c) no `player` lifecycle person is `pending` or `quarantined`; (d) every `coaches` row has an open `db-coach` binding and every `coordinators` row an open `db-coordinator` binding. | Universe registered for the league; **100 % of players bound and ready** (P5-03 reported `2,847/2,847` roster players bound on a full seed); no pending/quarantined player people; 0 unbound coaches; 0 unbound coordinators. | The reviewed lifecycle manifest is applied to the franchise database and `db-player` bindings written by the load (`pipeline/load_save.load_personality` with `--personality-manifest/--personality-review`) or, for a base created without one, `tools.personality_inventory apply --snapshot` + `bind-players` (after `register`), plus the reviewed staff manifest (`staff` → `apply`). Runbook: `PROJECT_SPEC.md` §7.11 and `docs/reference/TUNING_LEAGUE.md` §2. Applying an inventory to the real franchise is JR's decision. |
| 5 | **nfl_history** — `nfl_history` 1999–2025 loaded | (a) all nine `nfl_*` tables exist (`nfl_players`, `nfl_player_seasons`, `nfl_games`, `nfl_team_seasons`, `nfl_coach_seasons`, `nfl_awards`, `nfl_draft_picks`, `nfl_player_links`, `nfl_history_loads`); (b) `nfl_player_seasons`, `nfl_games`, `nfl_team_seasons` and `nfl_coach_seasons` each span **1999–2025** with 27 distinct seasons; (c) positive row counts in `nfl_players`, `nfl_awards`, `nfl_draft_picks`, `nfl_player_links`; (d) `nfl_history_loads` records all eight kinds: `players`, `stats`, `games`, `teams`, `awards`, `draft`, `link`, `coach_baseline`. | All nine tables present; min 1999 / max 2025 / 27 seasons in all four season tables; all four counts > 0; no missing load kind. | Once per franchise database, by hand after its first save load and before the first season archive: `python3 -m engines.nfl_history init --db <db> --snapshot <pc_save_reader json> --apply` (load, link, coach-baseline); check with `engines.nfl_history status --db <db>` and `check --db <db>` (`PROJECT_SPEC.md` §3.3x). |
| 6 | **features** — `personality.features show` all `active` | (a) `personality_feature_modes` exists and the league is registered; (b) every one of the 20 `personality.features.FEATURES` (in canonical order `producers … media_voters`) has mode `active` for `league_state.madden_league_id`. | 20/20 active, none `off`/`shadow`/missing. | `python3 -m personality.features show --dsn <dsn>` prints the same table; switching on is JR's step after the clearances and shadow season (`python3 -m personality.features activate-cleared --review <JR's review> --set-by <actor> --dsn <dsn>`; `PROJECT_SPEC.md` §7.11 / `PERSONALITY_ACTIVATION_PLAN`). |

**Not part of this pre-flight:** P7-02/P4-08 save-side checks (`P4_08_MODDED_SAVE_CHECKS.md`), P7-04 `league_office
setup` read-back, P7-06's week-1 run, P7-08's Whitfield insertion, and the save's own contents (the verifier reads
only the franchise database).

## State as of 2026-12-16

The pre-flight is **not yet run** because the canonical franchise database does not exist (P7-03 is open). It is
also **not expected to pass on `madden_mu2026`**, the rehearsal database: `docs/reference/CLOSE_OUT_STATUS.md`
records `team_owners` 0, `nfl_games` 0 and `nfl_player_seasons` 0 (history not loaded), and all 20 personality
features `off`; P1-11's applied `staff:scout` batch alone does not bind the roster players. Those are seed gaps
the canonical start must close before P7-05's checklist can pass, and `tools.seed_verify` will name each one.

## Files

- `tools/seed_verify.py` — the read-only verifier and CLI (`check_owners`, `check_coaches`, `check_gms`,
  `check_lifecycle`, `check_history`, `check_features`, `verify`, `format_text`).
- `tests/test_seed_verify.py` — 9 offline tests (fake cursor built from the real approved owner/coach files; every
  failure class; CLI exit codes, JSON/`--out`, refused databases).
