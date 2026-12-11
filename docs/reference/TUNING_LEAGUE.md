# The Tuning League

The disposable league Project Mu tunes against (CLOSE_OUT_CHECKLIST P2). It is driven by the same code paths as the
live franchise but can be thrown away at any point, and it cannot leak into the real franchise.

## 1. Saves

| Save | What it is | May it be simulated? |
|---|---|---|
| `CAREER-MUBASE` | The creation input, hash-pinned in `data/baselines/` (P0-6). Never opened in game. | **Never.** |
| `CAREER-MU2026` | The tuning baseline: the post-`league_office setup` save — 32 user teams, fill-roster off, morale 50, 2,847 players bootstrapped (P2-09). | **Never.** It is only a clone source. |
| `CAREER-TUNE-<name>` | A disposable clone of `CAREER-MU2026`, one per tuning run (`CAREER-TUNE-P2A`, `CAREER-TUNE-RETIRE`, …). | Yes; only with the `/man` rules below. |

Saves live in `MADDEN_SAVES_DIR` (`.env`; default `/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/`). The
franchise list in game strips the `CAREER-` prefix, so `CAREER-TUNE-P2A` is the tile `TUNE-P2A`.

- **Make a clone:** `python3 -m tools.madden_pilot clone-save --from CAREER-MU2026 --to CAREER-TUNE-<name>`. It is a
  file copy, not a screen action. An existing `CAREER-TUNE-<name>` file is replaced, so re-cloning is the "fresh
  save" reset. **The copy is then capacity-pruned** (`pipeline/save_reader/prune_capacity.mjs`): `Highlight` goes
  from 3,200 allocated rows to 512, freeing 596,736 bytes of the 20 MiB unpacked window the modded season used to
  truncate at. The game keeps the smaller capacity when it rewrites the save, so one prune per clone lasts the
  whole run; a refused prune leaves the plain copy, prints a warning and records `pruned: false` in `result.json`.
  See `docs/in_progress/SAVE_CAPACITY_PRUNE_PLAN.md` §9.
- **How many:** keep the clone for the active run plus at most one predecessor with the same name. Delete older
  `CAREER-TUNE-*` clones by hand when a run is done. Never delete a `CAREER-MU*` file.
- **Quit rule:** the pilot may only load, sim and quit `CAREER-TUNE-*` saves, and never while `pipeline.watch_save`
  runs.

## 2. Databases

Tuning databases live in the `madden-db` Docker Postgres container (see `postgres-docker.md` in the user memory /
`PROJECT_SPEC.md`). The name **must** start with `madden_tune_`; every command below refuses any other name.

| Database | What it is |
|---|---|
| `madden_mu2026` | The live franchise database (LeagueID 1287775425). Never a tuning destination. |
| `madden_tune_<run>` | One disposable database per tuning run. Dropped and recreated freely. |

A clone keeps the live franchise's LeagueID. That is why:

- `pipeline.watch_save` skips `CAREER-TUNE-*` by default; a `--dsn` naming a `madden_tune_*` database (or
  `--allow-tune-save`) is the deliberate opt-in, and a tuning clone whose destination is any other database is
  refused (P1-24);
- **tuning clones get no registry entry** (P2-04). The registry (`db/franchises.py`) is keyed by LeagueID, so
  registering a clone would collide with the live franchise. Tuning ingests are driven manually with `--dsn`. The
  LeagueID is still stamped into `league_state` (never into the registry) because the personality universe keys on
  it.

Consequence of having no registry entry: a tuning database has **no user team**, so the inbox scan, user-facing
notifications and the next-week mod pack are skipped. That is correct for a tuning league — every decision in it
is a CPU decision, which is exactly what P5 measures.

### Register the lifecycle universe (P5-02's blocker, JR 2026-11-16; auto-registered since M-3795/M-3807)

A tuning database starts with **no registered personality lifecycle universe**, so every relationship envelope the
producers find is held `universe_unregistered`, `persona_relationship_events` stays empty, and a shadow season
measures the held queue instead of the trust graph. JR's ruling: register the universe in the tuning database —
`relationship_producers flush` alone is not a fix (with no universe it holds everything again).

- **Auto-registration (`pipeline.watch_save`, `register_tuning_universe`):** every non-dry-run tuning `--dsn` ingest
  of a `CAREER-TUNE*` clone into a `madden_tune_*` database **that goes ahead** (`--auto-init`/`--reseed` fresh
  seed, `new_week`, `new_stage`, or `--force`; never on `--dry-run`, a refused ingest, or a `no_op` return such
  as `same_week`, `same_stage`, `older_week`, `season_gap`, or `no_current_week`) idempotently registers
  `persona_lifecycle_universes` and writes `captures/<timestamp>/universe.json` beside
  `captures/<timestamp>/save.json` on both the initial registration (`registered`) and every subsequent
  proceeding ingest (`exists`). On a fresh seed (`--auto-init`/`--reseed`), `setup_tuning_dsn` stamps
  `league_state.madden_league_id` before registering; on a subsequent proceeding ingest without seeding,
  `process_save` calls `register_tuning_universe` right before `run_ingest` using the snapshot's
  `franchise.league_id` directly (without re-checking `league_state.madden_league_id`, though
  `personality_inventory register` and `apply` still check that stamp).
- **Recommended setup order (before starting `season_loop`):**
  1. **Pre-create the database** on the week-1 clone (`pipeline.watch_save --once --auto-init --dsn ...`), which
     creates/seeds `madden_tune_<run>`, stamps `league_state`, registers the universe, and writes
     `captures/<timestamp>/universe.json` beside `save.json`.
  2. **Set switchboard modes** (`python3 -m personality.features set ...`) — and, when running with reviewed
     identities, run `export` → `preview` → `apply --snapshot` → `bind-players` below.
  3. **Start `engines.tuning.season_loop`** so tick 1 (`_seed_week_personality`) and every subsequent week run
     with the registered universe and switchboard modes already in place.
- **Start-season constraint:** `start_season` (and `start_cutoff`, `{season, "league_start", 0}`) is anchored to
  `snapshot["season"]["calendar_year"]` of whichever proceeding ingest first registers the universe (falling
  back to `save_season` only if the snapshot omits `calendar_year`, so `--season` overrides cannot desync
  `start_season` from the hashed snapshot). `preview` refuses any cutoff earlier than `start_cutoff`
  (`cutoff precedes the universe start`), so a `roster:2026` anchor must be registered from a 2026 snapshot
  before advancing into 2027.
- **Which `universe.json` + `save.json` pair to use:** do **not** run `personality_inventory universe` to mint a
  second random `mu:<uuid>` on an already-registered database (`register` refuses a second universe for the same
  league with exit 4). Instead:
  - To verify registration (`register` → `"reused": true`) or run `preview` at `start_cutoff`, pair `universe.json`
    with the **starting** capture's `save.json` (the capture whose `snapshot_sha256` matches
    `universe.json["initial_snapshot_sha256"]`).
  - To run `preview` / `apply --snapshot` at a later cutoff (after `start_cutoff`), pair that capture's
    `captures/<timestamp>/universe.json` (same registered record) with that same capture's `save.json`.

If you pre-register or re-verify by hand, `personality_inventory register` takes the matching pair:

```bash
DSN="host=localhost dbname=madden_tune_p502 user=postgres password=postgres"   # the run's madden_tune_* database
CAP="captures/2026-11-13_111130"             # the registering capture (or the matching start snapshot + universe.json)
SNAP="$CAP/save.json"
UNI="$CAP/universe.json"                     # written by watch_save; or minted once via `personality_inventory universe` before any ingest

.venv/bin/python3 -m tools.personality_inventory register --universe "$UNI" \
    --snapshot "$SNAP" --dsn "$DSN"
```

The fingerprint is an identity anchor, not a re-read: keep the starting `save.json` you registered with, because
`register` and a `start_cutoff` `preview` refuse a different snapshot (catching "registered from the wrong save").

- **Idempotent.** Re-running the same pair prints `"reused": true` and writes nothing; `--dry-run` rolls back.
- **Refused, exit 4, reason printed:** a universe built for another league than the snapshot; a universe whose
  `initial_snapshot_sha256` is not this snapshot's fingerprint (wrong save, or the universe was built before it);
  a database whose `league_state.madden_league_id` is unset (no save loaded yet) or names another league; a changed
  record for a universe already registered (registrations are immutable); a second universe for the same league.
- **What it writes:** one `persona_lifecycle_universes` row — the `mu:<uuid>` that `read_contract_activation`,
  `league_office_personality` and the producers all key on. Nothing else.
- **What it does not do:** it creates no identities, and it does not re-label the held queue. Held envelopes only
  append once their subject has a core profile and a `db-player` alias, which is the reviewed lifecycle import
  (`preview` → review → `apply`, then a save load to bind the player IDs;
  `docs/done/PERSONALITY_DRAFT_INTEGRATION_PLAN.md` §2.6). The `reason` column is written when the producers
  re-examine the rows (`store._held_reasons`, called by `flush_pending`), so after `register` the queue moves from
  `universe_unregistered` to `subject_unresolved` on the next tick **or on one `engines.relationship_producers
  flush`**, which appends nothing until identities exist. Measured on P5-02 (2026-11-19, `p5-identities`):
  `register` alone left all 4,639 rows reading `universe_unregistered`; the flush then re-examined them, appended
  0 and wrote `subject_unresolved` on 4,639.

### Import the reviewed identities, then bind `db-player` (JR 2026-11-16)

A tuning database is ingested **before** its reviewed identities exist, so its load observed only: no
`persona_core_profiles`, no `persona_core_aliases`, and every held envelope's subject (a `db-player` id) is
unresolved. The identities come from the same reviewed path the live franchise uses — `preview` → **JR's review** →
`apply` — plus one step a live load does for you and a tuning ingest never had the chance to:
binding `db-player` for the players that ingest already wrote.

```bash
DSN="host=localhost dbname=madden_tune_p502 user=postgres password=postgres"   # the run's madden_tune_* database
CAP="captures/2026-11-13_111130"              # the snapshot capture (for start_cutoff, the registering capture)
SNAP="$CAP/save.json"
UNI="$CAP/universe.json"
UID="$(python3 -c "import json;print(json.load(open('$UNI'))['universe_id'])")"

# 1. the state this database is in: the preview's `existing` input (it has seeded legacy GM persona rows)
.venv/bin/python3 -m tools.personality_inventory export --universe "$UID" --dsn "$DSN" \
    --out /tmp/opencode/export.json

# 2. the manifest JR reviews (exit 3 means some people are still unclassified; the manifest is still written)
.venv/bin/python3 -m tools.personality_inventory preview --snapshot "$SNAP" \
    --universe "$UNI" --classifications /tmp/opencode/classifications.json \
    --cutoff /tmp/opencode/cutoff.json --existing /tmp/opencode/export.json --out /tmp/opencode/manifest.json

# 3. the reviewed apply; --snapshot is the evidence `register` insists on, re-checked before any write
.venv/bin/python3 -m tools.personality_inventory apply --manifest /tmp/opencode/manifest.json \
    --review /tmp/opencode/review.json --expect-hash <manifest_sha256> --snapshot "$SNAP" --dsn "$DSN"

# 4. the binding the ingest could not make: players.madden_pgid → the manifest's save-pgid identities
.venv/bin/python3 -m tools.personality_inventory bind-players --manifest /tmp/opencode/manifest.json --dsn "$DSN"

# 5. drain: the next producers tick flushes the queue, or drain it at once
.venv/bin/python3 -m engines.relationship_producers flush --dsn "$DSN"
#    (or: .venv/bin/python3 -m engines.relationship_producers run --season 2026 --tick 3 --dsn "$DSN")
```

- **This is the reviewed path, and only that path.** `classifications.json` is JR's receipts (which scope —
  `roster:2026`, `class:2027`, `staff:<role>`, `person:player:<uuid>` — is generated, real or unknown); the manifest
  is what a reviewer edits and approves, and `validate --rehash` recomputes the hashes after an edit. There is no
  auto-generation command for a database: a person the manifest does not classify stays `pending`, and its
  envelopes stay `subject_unresolved`. **`--dry-run`** on steps 3 and 4 rolls the whole transaction back, and
  `preview` writes only `--out`, so the whole sequence can be rehearsed before JR approves it.
- **A standing-rule review is accepted only for arrivals.** `review.json` may name a rule instead of a person —
  `{"reviewer": "standing-rule:PLAYER_IDENTITY_ARRIVALS", "approved_by": "JR", "approval_ref": "M-3164 D1–D4", ...}`
  plus the usual hash, decision, reason and date — and `apply` then checks it against the manifest's own scopes:
  every scope must be `arrival:<season>` or `class:<season>` (M-3212). It is refused over a `roster:`, `person:`,
  `staff:` or revert scope, so it cannot stand in for JR's review of a tuning database's anchor roster. It records
  that JR's standing approval already covers the scope; it does not replace his review of a manifest hash when one is
  asked for (PLAYER_IDENTITY_ARRIVALS_PLAN §2.2).
- **`export` first.** The tuning database already has legacy persona rows (the seeded GMs, `legacy_persona_ids` in
  the export), so a preview without `--existing` preconditions the manifest on an empty lifecycle state and `apply`
  refuses it with `lifecycle state changed since preview; preview and review again`. Export, preview from that
  export, apply — all three on the same unchanged database.
- **`--snapshot` is checked the way `register` checks it** (`lifecycle_store.import_identities`, exit 4, the reason
  printed, before any write): the manifest's universe must name that snapshot's league; the manifest must have been
  previewed from that snapshot (its `input_hashes.snapshot`); `league_state.madden_league_id` must be set and equal
  (an unset stamp means no save was ever loaded); and the league must not already be registered to another universe.
  The apply registers the universe if this database has none, so steps 1–4 work whether or not you ran `register`
  first.
- **`bind-players` binds only verified pairs**: `players.madden_pgid` (the value the ingest matched on) to the
  universe's open `save-pgid:<lifetime>` binding. It reports `no_binding` for a player the manifest did not
  classify, `no_pgid` for a row without a pgid, and raises (rolling the pass back) if a player id already belongs to
  another person. Idempotent: a re-run reports `already`.
- **What it writes:** one `persona_core_profiles`/sliders/traits row per initialized person, its
  `persona_lifecycle_people` row, its lifecycle bindings (source-person, save-pgid, db-player) with the matching
  `persona_core_aliases`, and one `persona_lifecycle_batches` row — plus the universe row if it was not registered.
- **The drain, once identities exist:** the next producers tick flushes the queue, or `flush` drains it at once.

Measured on a scratch copy of `madden_tune_p5_02` (2026-11-16, `builder-28`; snapshot
`captures/2026-11-13_111130/save.json`, league 1287775425, `roster:2026` classified generated for the proof only):

| | before | `apply --snapshot` | `bind-players` | one `run --season 2026 --tick 3` |
|---|---:|---:|---:|---:|
| `persona_lifecycle_universes` | 0 | 1 | 1 | 1 |
| `persona_core_profiles` | 0 | 2,847 | 2,847 | 2,847 |
| `persona_core_aliases` `db-player` | 0 | 0 | 2,847 | 2,847 |
| `relationship_pending_events` `universe_unregistered` | 4,639 | 0 | 0 | 0 |
| `reason = 'subject_unresolved'` | 0 | 4,639 | 4,639 | **0** |
| `status = 'APPENDED'` | 0 | 0 | 0 | **4,639** |
| `persona_relationship_events` | 0 | 0 | 0 | **6,968** |

The apply alone moves nothing appending-ward (the universe exists, the subjects still have no `db-player` id); the
binding makes them resolvable; one tick then appends all 4,639 held envelopes and writes 6,968 ledger events (the
4,639 flushed plus the tick's own 2,329). The scratch database was dropped afterwards. `builder-26` measured the
same register step followed by a flush: 4,639 `universe_unregistered` → 0 and 4,639 `subject_unresolved`, with no
events.

The full reviewed import — the classifications JR actually signs — is **JR's to approve**, database by database. A
tuning run that needs the trust graph measures P5 against a database whose identities were imported this way, and
the shadow report may not claim more than that.

### P5-02 decided (2026-11-19)

JR answered all five `REVIEW.md` §7 items, and `p5-apply` wrote the final pair from the drafts —
`data/tuning/seasons/p5-02/classifications.json` and `cutoff.json`, the same three receipts with
`reviewed_at` = `effective_at` = 2026-11-19 and `reviewer` **JR** (the `*.draft.json` files stay beside them for the
record). The decisions, so the next database does not re-litigate them:

1. **The two player receipts are `generated`.** D11–D13 hold for a tuning league: the 2,847 loaded roster players
   and the 389-man 2027 class are fictional characters with engine-generated profiles, and no research is done into
   the real person a name matches.
2. **`staff:scout` is carried forward verbatim** from `data/personality/p1_11_scout_receipt/`.
3. **GMs belong in the lifecycle; owners are maintained outside the save, in Project Mu only.** Neither is part of
   this import — it needs work that does not exist yet (see the follow-on note below).
4. **Dates and reviewer approved:** `reviewed_at` and `effective_at` 2026-11-19, `reviewer` `JR`.
5. **The cutoff is the universe's registered start**, `{2026, league_start, 0}` — the only checkpoint that allocates;
   at the save's week 2 all 2,847 roster players would be held `resolve_by_alias` and `bind-players` would bind
   nothing.

Measured offline on P5-02's own snapshot (2026-11-19, nothing written to the database): `preview` gives **3,236
people, all `generated`/`initialize`** (2,035 Signed + 535 FreeAgent + 277 PracticeSquad + 389 Draft), `unresolved`
0, **2 `unsupported_status` issues** (`players[853]` `Created` "Generic Player", `players[1516]` `None` "Carter
Landry"), exit 0 — `manifest_sha256` `0e6b5c3b…`. With the database's own `export` as `--existing` the people,
actions, counts and issues are byte-identical and only `preconditions.existing_sha256` — and with it the manifest
hash, `e609e273…` — moves, because the tuning database holds 32 legacy GM persona ids and no lifecycle people. That
`--existing` manifest is the one **reviewed and applied**, after a fresh backup: without it `apply` refuses
`lifecycle state changed since preview`.

**Applied 2026-11-19 (`p5-apply-2`)** on JR's "P5-02 looks good", the database's only write since `register`:
backup `data/tuning/backups/p5_02-20261119_110448.sql.gz` (1,790,149 B, sha256 `d665c80f…`, 205 tables), the
export re-hashed to `1ddfb6be…` (the precondition, so no fresh preview was needed), `apply` **initialized 3,236**
in 1 m 23 s (`batch_id` `e609e273…`, `after_sha256` `d4eeadf5…`, 0 pending, 0 quarantined — the dry run first was
byte-identical), `bind-players` **bound 2,847** (0 `no_binding`, 0 `no_pgid`), and one `producers flush`
**appended all 4,639** held envelopes. Measured after: **3,236 `persona_core_profiles`**, 3,236 `ready` people, 9,319
`persona_core_aliases` (3,236 `save-pgid:1` + 3,236 `source-person` + 2,847 `db-player`), **4,639 `APPENDED` / 0
held**, **4,639 `persona_relationship_events`**, one `applied` batch, the universe still 1. A second `flush` appended
**0** — idempotent. Full receipt: `data/tuning/seasons/p5-02/REVIEW.md` §10. No save was opened.

**Out of scope, one unit for a builder: "staff into the lifecycle".** JR wants GMs in the lifecycle and owners from
Project Mu's own data, and the profiles are ready — `personality/coach_profiles.lifecycle_entries()` and
`personality/owner_profiles.lifecycle_entries()` emit 96 coach and 32 owner entries, all `approved` by JR 2026-11-07 —
but nothing consumes them outside the tests, and `personality_inventory --staff` wants
`{role, aliases, source_person_id, profile, creation_receipt}` where the entries carry
`{key, name, role, birth_key, alias, initial_values, review_receipt}`, so an adapter is missing. The lifecycle rules
are strict (`personality/lifecycle.py:_staff_people`): `real` without a profile stays `pending
real_profile_missing`, `generated` with a profile is `quarantined`, `generated` without a `creation_receipt` stays
`pending missing_creation_receipt`. GMs have no staff-entry path at all — only `python3 -m personality adopt --gm
--universe …`, which adopts the 32 legacy `gm_profiles` rows. So the unit is **adapter + GM adoption + the three
receipts (`staff:coach`, `staff:gm`, `staff:owner`)**, and none of it blocks the held envelopes, which need only the
two player receipts.

## 3. Create, reset, drop

Use the repo's virtualenv: `.venv/bin/python3`.

The DSN for a tuning database (local Docker Postgres):

```
DSN="host=localhost dbname=madden_tune_p2a user=postgres password=postgres"
```

### Create and first ingest

```
.venv/bin/python3 -m pipeline.watch_save "$MADDEN_SAVES_DIR/CAREER-TUNE-P2A" --once --auto-init --dsn "$DSN" --no-articles --no-freeze
```

`--auto-init` with a `madden_tune_* --dsn` creates the database from `db/init_db.sql`, seeds it
(`db/seed_clean_db.py`: 32 teams, league state at the clone's season/week, coaches, GMs, draft picks, writers,
Napper), stamps the LeagueID and then performs the first load of the clone. This is the only path that creates a
tuning database.

### Reset (drop, recreate, re-seed, re-ingest)

```
.venv/bin/python3 -m pipeline.watch_save "$MADDEN_SAVES_DIR/CAREER-TUNE-P2A" --once --reseed --confirm-reseed madden_tune_p2a --dsn "$DSN" --no-articles --no-freeze
```

`--reseed` drops `madden_tune_p2a`, recreates it, seeds it from the clone and ingests it again. It needs
`--confirm-reseed` with the exact database name, and it refuses `--dry-run`. This is the P2-06 reset path.

### Drop just the database

```
.venv/bin/python3 -c "from db import franchises; franchises.drop_db('madden_tune_p2a')"
```

`drop_db` refuses reserved/off-prefix names, but use the exact name anyway. Do not drop with `psql`.

### List tuning databases

```
docker exec madden-db psql -U postgres -Atc "select datname from pg_database where datname like 'madden_tune_%' order by 1"
```

### Freezes

Tuning runs pass `--no-freeze`: the tuning database is disposable and the clone save already exists. Leave the
flag off only when a freeze is needed to debug a specific ingest.

## 4. Media and API budget (P2-07)

A tuning ingest must never spend API budget on articles.

- `--no-articles` skips the newsroom slate and (with it) the press-conference run.
- The watcher additionally sets **`MU_NO_LLM=1`** in the ingest child process whenever the destination is a
  `madden_tune_*` database. Under that switch `engines/gm_llm.make_llm` returns `None` (every GM, scouting and
  inbox seam falls back to its template) and `engines/llm_provider.generate_text` refuses with `LLMDisabled`.
- An explicit `MU_NO_LLM=0` in the environment is the operator's deliberate override and wins.

Proof: after the P2-04 ingest, `llm_usage` in `madden_tune_p2a` is **0 rows**, and the GM talks that ran were
template-driven.

## 5. Isolation proof (P2-04, recorded 2026-11-09)

Clone `CAREER-MU2026` → `CAREER-TUNE-P2A`, ingest into `madden_tune_p2a`, and the live database does not move:

| | `madden_mu2026` before | `madden_mu2026` after | `madden_tune_p2a` |
|---|---:|---:|---:|
| `league_state` | 2026 / 1 | 2026 / 1 | 2026 / 1 |
| players | 2,847 | 2,847 | 2,847 |
| games | 272 | 272 | 272 |
| news_feed | 0 | 0 | 0 |
| llm_usage | 0 | 0 | 0 |
| schema_migrations | 131 | 131 | 131 |
| database size (bytes) | 34,499,931 | 34,499,931 | 31,632,731 |

Check it yourself before and after any tuning ingest:

```
docker exec madden-db psql -U postgres -d madden_mu2026 -Atc "
select 'league_state='||current_season||'/'||current_week from league_state
union all select 'players='||count(*) from players
union all select 'games='||count(*) from games
union all select 'news_feed='||count(*) from news_feed
union all select 'llm_usage='||count(*) from llm_usage
union all select 'size='||pg_database_size('madden_mu2026')"
```

## 6. Season and offseason driving (P2-03 decision)

**Decision (2026-11-09): Mu drives every offseason stage through the save writer; the pilot advances exactly one
stage at a time and never sims through the offseason.**

The reasons:

- This is the production design. `pipeline/league_office.py` runs once per stage after JR advances Madden, plans
  Mu's moves for that stage (contracts, re-signings, free-agency waves, combine, pro day, draft, UDFA, cutdown) and
  writes them into the save; `watch_save` ingests each offseason stop as a stage.
- Simming through the offseason would let Madden's CPU make the cuts, signings, draft picks and retirements that
  P5 exists to tune. The result would measure Madden, not Project Mu.
- The 8 stops are in [`MADDEN_OFFSEASON_WALKTHROUGH.md`](MADDEN_OFFSEASON_WALKTHROUGH.md): Staff →
  Re-sign → FA prep → Free agency → Combine → Pro day → Draft → Recap/UDFA → preseason. Each is one Advance.

So a tuning season is a loop, not one long sim:

1. Pilot: load the clone, **advance exactly one stop** (`python3 -m tools.madden_pilot advance --save
   CAREER-TUNE-<run>`), let the autosave stand, quit.
2. Mu: `watch_save --once --dsn madden_tune_<run> --no-articles` (watcher stopped, Madden closed). The league
   office writes the stage's decisions into the save. While Madden27.exe is open, run it with
   `LEAGUE_OFFICE_FRANCHISE_CLOSED=1`.
3. Pilot: reload the written save and advance one more stop.
4. Repeat through the offseason; the regular season and playoffs can be simmed in one go up to the stop the
   pilot needs.

`advance` is the loop's step: one advance press from the hub (FORCE ADVANCE + SIM AHEAD, or the offseason
stage's own advance), the stop header read before and after, the autosave copied over the named save, then a
quit to the franchise list. It refuses anything but `CAREER-TUNE-*` and refuses while the watcher runs.

**The progression state is bootstrapped when the database is seeded — from the week-1 clone.** A tuning
database never runs `league_office setup`, so the ingest that creates one also applies the same neutral
bootstrap setup gives a live franchise (`bootstrap_pass(..., form_neutral=True)`, gated on every
ConfidenceRating being 50). Without it the league office refuses at the first progression stage —
OFFSEASON_START and the next season's first regular week both stop with "explicit neutral bootstrap
required".

That gate is why `season_loop` seeds the database **right after the clone, before the season is simmed**:
a played season's save has drifted ConfidenceRatings (2026's playoffs save held 50, 52, 49, 51, 48, 53 …), so
the bootstrap refuses it silently and the whole offseason stops at OFFSEASON_START (2026-11-10,
`madden_tune_p2f` and `p2g`). The clone's week-1 state is still neutral. A `--resume` has no week-1 clone to
seed from, so it refuses when its database is missing rather than bootstrapping from a played save.

**A newcomer is healed at any ingest, not only the load that first sees him.** The seeding bootstrap covers
the clone's players, not the ones who join later: a drafted rookie first appears in a later ingest and had no
state, so `madden_tune_p2g`'s 2027 week 1 failed its whole REGULAR_WEEK plan with "player 2848: explicit
neutral bootstrap required" (389 rookies; 23 of them already off ConfidenceRating 50). A player Mu has never
tracked — no `progression_player_state` row and no `progression_events` row — is now seeded at any ingest
(`bootstrap_new_players` → `progression_checkpoint.bootstrap_untracked`, and again by the league office before
it plans a progression stage), at the league year the stage belongs to (`DRAFT` in 2026 is application season
2027) and with form neutral; his save ConfidenceRating is Madden's own and is not the neutrality proof the
setup pass demands. A rookie stranded by an older load, an unrecognised stage, a missing rating or an
exception is healed next time. A player with events but no state stays a hard failure, and the seeding load
itself is left to the gate above (the hook does nothing while a database has no progression state at all).
The live league gets the same rule: its first rookie class would otherwise fail the same way.

**A player whose state is *behind* the season blocks the whole plan, and the plan names him (M-3285, 2026-12-01).**
`p5loopd`'s 2028 lost 17 `REGULAR_WEEK` plans, one per week, to `ProgressionStateError: weekly progression
requires the authoritative season; reconcile offseason first`. Every 2027→2028 offseason event had applied
(2,731, WRITTEN), so the office had run: the blocker was **coverage**. Three players in the 2028 save still
carried `application_season 2027`. Each is a **recycled PresentationId** — a veteran who was out of the save
at the offseason stop (so the pass never reconciled him) and whose pgid Madden gave, in the new league year,
to a different, much younger player: p5loopd's 2402/2431/2560 are ages 34/34/33 at HB/FB/MIKE in 2026 and
22/22/23 at QB/CB/K in 2027, and `players`, matched on the pgid, still holds the veteran's row — so the old
state now sits under the new person. The pass now raises **one** error naming
every such player (player id, pgid, name, the season he is reconciled at) instead of the first one, and before
planning a season run:

```
python3 -m tools.progression_state_check --db madden_tune_<run> --season <Y>
```

It is read-only. Exit 0 means every player's authoritative state is that season; exit 3 lists the players
whose state is not — behind it or ahead of it, the same `<>` predicate the plan refuses on — with their stored
seasons and the reuse evidence, and `--all` adds the ones with no row in that season. It counts from
`player_seasons`, not from the save, so it can only over-count against the plan (a player the database puts in
the season need not be in the save's snapshot), never miss one.
**What to do about a recycled pgid is not decided yet** — re-bootstrap him from the save, or carry his state
forward with zero development — so a tuning run that hits one stops until JR rules (M-3285, asked on the board).

**The draft order is locked by the watcher.** The live franchise's Draft Room locks it by hand; with a
`madden_tune_*` destination the ingest calls `engines.draft_room.lock_order(cur, season + 1)` before the DRAFT
stage runs, so the league office has picks to write. Without it the run logs "no draft order … no picks
planned" and files nothing.

**The "already locked" guard counts standard picks only.** `compensatory_picks_run` inserts the comp picks
*numbered* at the free-agency waves, before the draft, so a guard that counts any numbered row reads a fully
comped class as locked and skips the lock. That happened to `madden_tune_p2g` (2026-11-10): its 10 comps were
numbered, all 224 standard picks were NULL, `lock_tuning_draft_order` returned early and the league office's
DRAFT stage signed only those 10. `standard_picks_locked` (numbered rows with an empty `pick_suffix`) is the
guard now.

**The tuning walk runs the draft-day trade channel** (M-4474 item 7, JR 2026-12-11). The live Draft Room
proposes a DRAFT_DAY trade as JR reaches each Round 1 pick (`engines.draft_room.clock_trades`), and a tuning
league has no JR, so `lock_tuning_draft_order` also calls `draft_room.tuning_clock_trades` after locking the
class (and on an already-locked retry). It runs the same per-pick generation for picks 1–32, capped at
`MAX_DRAFT_DAY_PROPOSALS` as the room is, and a deal with no user-controlled team on either side is stored
APPROVED with `auto_approved` (`run_draft_day(auto_approve_cpu=True)`): the league office's `step_engine_trades`
writes it in the same ingest and `decision_compare.trade_counts` counts it in A4.offseason, which is where the
real 45–84 band's draft-window trades come from. A user-controlled side stays PROPOSED, and the live Draft
Room's default (`auto_approve_cpu=False`) is unchanged. The pass is idempotent, so a retried DRAFT ingest
proposes the same picks.

The whole season is one command (`engines/tuning/season_loop.py`, P2-05): clone, the **week-by-week season** below,
the stage loop above one stop at a time through the eight offseason stops **and the preseason weeks and
cut day**, then a season report scored against the real-NFL targets. The offseason loop ends when an advance
lands on the next regular-season week. The preseason hub header reads like a regular-season one
(`2027. WEEK 1`), so the stop comes from the save (`PRESEASON_<n>`) and the cut day is the week the league
office detects as CUTDOWN.

```
.venv/bin/python3 -m engines.tuning.season_loop --run p2c
```

It writes `data/tuning/seasons/p2c/` (pilot run dirs, `week_NN/` per in-season stop, `stop_NN/` per offseason
stop, `snapshot.json`, `season_<year>.md|.json`, `decisions_<year>.md|.json`, `progress.json`, `run.json`).
Use `--no-offseason` to stop after the postseason while the offseason screens are still being catalogued.

### 6a. The week-by-week season (P2-10)

**The regular season and the playoffs are walked one stop at a time, the same way the offseason is** (JR,
2026-11-10). Simming the season in one `sim-season` meant the weekly league office never ran — `madden_tune_p2g`
had 0 of 18 `REGULAR_WEEK` runs — so in-season trades, mid-season coach changes, depth charts, the agent loops
and the in-season progression checkpoints (~30% of annual growth) never happened, and the A3/A4 decision gates
could not be measured. Each stop is now:

1. `tools.madden_pilot advance --save CAREER-TUNE-<run>` — exactly one stop (a regular-season week or a playoff
   round), the autosave copied over the named save, then a quit to the franchise list;
2. `pipeline.watch_save --once --dsn madden_tune_<run> --no-articles --no-freeze` with
   `LEAGUE_OFFICE_FRANCHISE_CLOSED=1` — the weekly engines **and the league office, writing that week's
   decisions into the save** (the same write a live week gets: trades, injuries, depth charts, the progression
   checkpoint);
3. the next week.

The walk ends after the advance that leaves the season: it lands on the offseason's first stop, which the pilot spells
two ways — `to.phase "OFFSEASON"` with `to.stop "STAFF"` (`p5loop3/week_01-4`) or the save fallback's
`{year: null, phase "STAFF"}`, which `jobs._save_header` returns when the postseason hub shows no header
(`p5loop3/week_06-4`, `p5loopd/week_16`). Both are outside `IN_SEASON_PHASES`, which is what ends the walk
(M-3278 NEW-2). That stop is ingested **after** the season snapshot, because Sunday's games still have to be read for the
report and Madden rolls the per-game tables over at the new league year. That ingest is Mu's `OFFSEASON_START`
write. The postseason is walked round by round too: each playoff save carries `week_index` 19–22, so the league
office plans one `PLAYOFF_WEEK` run per round (`league_week` is the round's week; the Pro Bowl, which has no
week, is week 23). A clean run from a week-1 base therefore writes 18 `REGULAR_WEEK` runs (weeks 1–18 — week 1 is
planned once, before the walk, by the seeded-week step below) and five `PLAYOFF_WEEK` runs (WILD CARD,
DIVISIONAL, CHAMPIONSHIP SUNDAY, PRO BOWL, SUPER BOWL). A database seeded before that step (and therefore
without a planned week 1) still has 17: measured on `p5loop3`'s 2027 season, 2026-12-01 (M-3229 LOW-2).

**What it costs (measured 2026-11-10, `p2h`, weeks 1–3):** an advance is 65–76 s (a franchise load, the week,
the quit) and a weekly ingest is 72–83 s, so about **2.4 minutes per in-season stop** — roughly an hour for a
season's 22 stops, on top of the clone, the season snapshot and the offseason walk. `progress.json` records
each stop's `advance_s` and `ingest_s`, which is how that number stays current.

**The seeded week is planned separately, right after the seeding load** (JR, 2026-12-01). The `--auto-init`
load that seeds the database cannot run the league office — it happens before the neutral progression
bootstrap the league office needs — and a second ingest of the same week is a no-op ("same_week"). So
`season_loop` runs the `league_office` CLI once for the clone's own week immediately after the seed and before
the first advance: a week-1 base plans **weeks 1–18** and the walk starts at week 2 with week 1 already
`WRITTEN`. The step is skipped for `--fast-season` (no weekly office at all) and when the base is not at a
regular-season week (the stage loop owns the offseason stages), and a failure is a `[WARN]` — the week then
stays unplanned, which is the old behaviour and what A4's seed-week rule (`decision_compare.weekly_shortfall`)
covers for a database seeded before this change. The step's own success test is the office's report, not its exit
code: only `status: "WRITTEN"` is ok, and a `FAILED` report is a failure even though the CLI used to exit 0 on it
(M-3253 HIGH-4; `pipeline.league_office` now exits 1 on a FAILED run and stays 0 for a dry run).

**No model calls.** The watcher sets `MU_NO_LLM=1` in the ingest child for any `madden_tune_*` destination, and
so does the seeded-week `league_office` call (`plan_seed_week`; the one office call the loop makes directly,
`env.setdefault("MU_NO_LLM", "1")`, M-3253 HIGH-3). Every weekly model seam (`gm_rationale`, `gm_talks` in
`pipeline/weekly_capture.py`, the scouting notes) falls back to its template under it, so a week-by-week season
spends no API budget and writes no `llm_usage` row. An explicit `MU_NO_LLM=0` is the operator's override.

**`--fast-season`** keeps the old one-shot path — `sim-season --to regular-season-end`, then `--to
playoffs-end` — and is for stat-only supersim work (P4) where the in-season league office is not wanted.

**Resuming.** `data/tuning/seasons/<run>/progress.json` records every step, every in-season stop with its own
`advance_s` and `ingest_s`, and whether the season reached its end. `--resume` restarts the walk from wherever
the save is, which is what the record is for: the database cannot say, because `league_state.current_week` is
games-week only and an offseason ingest keeps the stored week. A `--resume` without a progress record, or
without its database, is refused rather than guessed. The step times are there to cost a full season: expect an
advance (a franchise load, one week, a quit) plus a full weekly ingest per stop.

```
.venv/bin/python3 -m engines.tuning.season_loop --run p2h                   # week by week (the default)
.venv/bin/python3 -m engines.tuning.season_loop --run p2h --resume          # on from the last stop
.venv/bin/python3 -m engines.tuning.season_loop --run p2h --fast-season     # one-shot sims, stat-only
```

Two places still belong to Madden inside that loop: the free-agency-week and UDFA live events must be skipped, and
the draft screen only advances by simming the draft. Mu plans its picks at DRAFT without writing them, the pilot
sims the draft, and Mu overrides Madden's simulated draft at RECAP_UDFA via `redraft` before UDFA runs (M-3557);
the ingest checks `roster_integrity` (`I1-I5`) and stops with `StepFailed` if any violation remains after the write. The one exception to the loop is P4's supersim
measurement, which only needs `--to regular-season-end` and never touches the offseason.

**Week 1 has one more Madden gate:** the Weekly Hub's draft-class card ("Which rookies will we see in April's
draft?") must be delegated before the week can advance. The pilot highlights the card with the arrow keys (it is
not always selected on arrival; the keys wrap) and holds **Q** (the footer's HOLD TO DELEGATE). The catalog models
this as `HUB_WEEKLY_DRAFT_CARD`, the only screen on which Q is allowed; Space is still never pressed there.

**Every weekly advance is Force Advance, not Next Week.** With all 32 teams user-controlled, READY TO ADVANCE
cannot run the week. ADVANCE WEEK opens READY TO ADVANCE / FORCE ADVANCE (plus JUMP AHEAD / SIM TO MIDSEASON); the
pilot presses Down once and confirms FORCE ADVANCE. `ADVANCE_MENU` anchors on READY TO ADVANCE so the overlay is
never mistaken for the Gameday tab behind it. FORCE ADVANCE then asks ATTENTION / "You have selected to skip
ahead multiple weeks" — the pilot presses Up to **SIM AHEAD** and confirms (`FORCE_ADVANCE_CONFIRM`).

## 7. Rules

- Never simulate `CAREER-MUBASE` or `CAREER-MU2026`.
- Stop `pipeline.watch_save` before any pilot sim; never kill it yourself.
- A tuning clone only ever enters a `madden_tune_*` database.
- Every tuning ingest runs with `--no-articles` and `MU_NO_LLM=1` (set by the watcher for a tuning `--dsn`).
- Tuning databases are disposable; deleting one is normal. Deleting a `CAREER-MU*` save is not.
