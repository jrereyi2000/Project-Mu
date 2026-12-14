# Project Mu: Draft Class Import and Photo-First Portraits Plan

**Status:** built and on main (2026-12-14); all 8 units merged. U2's catalog entries are written from `load_draft.mov` and await their first live run.
**As built:**
- U6: `passes` is a list of dicts (`{kind, years?, route, sha256}`), so the manifest example above changed; a re-run replaces it and restarts from `normalized.png` rather than double-aging. The swap needs `team` and `team_colors` together, which the batch runner fills from the player's team at generation time (a draftee has none until he is drafted); with no team the swap is the plain white tee.
- U7: the sheet embeds 640 px JPEGs rather than full PNGs, and the verdict is a CLI (`review mark`) rather than a button, so the sheet stays a static file.
- Naming: the committed class files keep the game's own `CAREERDRAFT-CFB<season>` name (no extension), while staging writes the fixed `CAREERDRAFT-DRAFTCLASS`; a year is never in the staged name, so the list holds exactly one entry and U2 has no year to read (D9).
- U8: portrait-ID allocation is opt-in (`--range LO-HI`). There is no proved free player range, so without a range an approved portrait without an ID is reported `needs_id` and nothing is written; the coach block 5324–5484 is always refused. Telling U8 which range is free is Q3's decision.
- U4: the ESPN team list must be `?limit=2000` (763 schools); `?limit=400` truncates it and drops 15 of 78 sampled FBS schools. `--dry-run` is offline by design, so ambiguity is only named on a real run. `iter_class` returns manifest dicts sorted by key; an archived photo is never downgraded by a later miss.
- U1: the save reader's `draft_class` entries carry no names (`{pgid, draft_position, initial_draft_rank, true_overall_ranking, visible}`), so `verify` resolves each row's name through the snapshot's `players` by pgid. `stage` also removes any other stale `DRAFTCLASS.*` in the saves folder after the atomic replace, which is what keeps the import list at one entry. An explicit `src` needs no manifest; the season's own class does.
- U3: band levels interpolate `PRIOR_PICK_OVR` onto each band's picks (74.8/74.0/72.2/69.0/65.0, undrafted 1.0 lower) rather than stepping it; the spread gate is one class-level check; a blank or Hidden dev trait counts as unknown, never as Normal; the CLI exits 0 on a FAIL verdict, because the gate is a signal for JR, not a blocker.
- U5: output detection tracks each image file's `(mtime_ns, size)` signature, so a command that overwrites the same filename is still seen; `profile` and the reference path reach the command as `MU_BROWSER_PROFILE` / `MU_BROWSER_REF_PATH` rather than invented flags; `BrowserBackend` is also exported from `headshots/local/__init__.py` (orchestrator fix `aa55b294`).
**Builds on:** PROJECT_SPEC §2.20, §3.3c, [`V2_MASTER_PLAN.md`](../in_progress/V2_MASTER_PLAN.md) §9 (draft class injection) and §10 (portraits), [`PORTRAIT_AGING_EXPLORATION.md`](../reference/PORTRAIT_AGING_EXPLORATION.md), [`HEADSHOT_PIPELINE.md`](HEADSHOT_PIPELINE.md).

**Goal:** The Madden draft class becomes CFB 27's class, every year, without Project Mu inventing a player or a rating. The class file is staged and imported through Madden's own import at Week 1; a measurement says whether its shape fits Project Mu. Portraits become photo-first: a real college player keeps his own face, a fictional CFB recruit gets a generated one, and the plate/donor machinery that exists to dress a generated torso retires.

**Delivers:**
- `data/draft/classes/cfb_<season>.<ext>` + `manifest.json`, one committed class per draft season.
- `tools/draft_class_store.py` — `stage` and `verify`, atomic staging under a fixed name, refused when the season has no class or more than one.
- `tools/madden_pilot` job `draft-class` with screens `DRAFT_CLASS_MENU` and `DRAFT_CLASS_FILES` in `catalog.json`.
- `engines/draft_class_shape.py` and `tools/draft_class_fit.py` — the expected rookie-class shape and the gate that measures an imported class against it.
- `headshots/portraits/` — `store`, `normalize`, `passes`, `review`, `install`.
- `headshots/local/backends.py::BrowserBackend`, registered as `"browser"`.

**JR's answers (2026-12-14):** D1 the class-file writer stays external (the MyDynasty Tool); Project Mu owns staging, the import and the gate, not the file format. D2 Madden accepts an import at any point; Week 1 of the regular season is the home. D3 importing the same class replaces, so re-import is safe. D4 no invented players: Madden's class is overwritten with CFB's, so donor ratings and donor slots retire. D5 aging for young adults works on the current models — the 2026 aging experiment's verdict is stale and is not a constraint. D6 seeds and retries are not requirements; the acceptance bar is a realistic face and JR's review, so the human eye is the retry policy. D7 free capacity is preferred over spend; a browser-driven generator is an acceptable route. D8 the class translation is tuned in the external writer, by JR, against the shape this plan measures. D9 the staged class name is fixed and carries no season (`CAREERDRAFT-DRAFTCLASS`): a year in the filename is the one thing a screen reader can misread and import the wrong class. D10 confirmed by JR (2026-12-14): the game does not need a year in the class filename, so the fixed name is final and no in-game check is owed for it.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `headshots/rookie_headshots.py:135 generate_player_headshot` builds a prompt from `make_headshot.IMAGE_PROMPT` (`headshots/make_headshot.py:23`), calls the image model, then `rembg` → `static/players/{id}.webp` + a 512² BC3 DDS. It re-parses the generator's own text line with `parse_line` (`make_headshot.py:101`). | The player path is prompt-first and has no source photo. It is the thing this plan replaces for new classes. |
| S2 | `headshots/headshot_appearance_generator.py:418 appearance` is a deterministic trait draw (sha256 of name+team+version, `:192`), male-coded ("handsome man" `:245`), ages stop at "mid-to-late 30s" (`:223`). | With no invented players it is needed only for CFB's fictional recruits, invented staff and the cast's first base image. It is not the primary path any more. |
| S3 | The jersey is generated by the prompt (`make_headshot.py:31-34`) and kept; only the coach path composites a real plate (`headshots/coach_headshots.py:44`, `jersey_plate.py:226`). `PROJECT_SPEC.md:1600` describes a shirtless player Step 1 that is **not in the code**. | The spec and code disagree; note it, and this plan retires the player plate path rather than completing it. |
| S4 | `headshots/local/backends.py:29 HeadshotBackend`, `:786 register_backend`, `:798 get_backend`. Mock, Diffusers and ComfyUI implementations exist. | A browser-driven generator is an adapter, not a new pipeline. |
| S5 | `headshots/facescan/landmarks.py` gives 68 points, regions and a neck band; `headshots/portrait_converter` crops on the alpha box with a 5% headroom. | Source-photo normalisation is assembly of existing parts. |
| S6 | `engines/ovr_weights.py:200 predict_ovr`, `:214 adjust_ratings`; fitted Madden 27 archetype formulas, `~91%` exact. | Any imported rating set must reproduce its own OVR or progression drifts it on the first load. `predict_ovr` is the check. |
| S7 | `engines/trade_value.py:79 PRIOR_PICK_OVR` — 75.09 at pick 1 to ~61 at 256; `prior_pick_curve` at `:267`. | The anchor the class shape is measured against. |
| S8 | `engines/progression.py:10` puts `dev(dev_trait, age)` directly in growth, and dev rank seeds the ceiling band (`:463`). | Dev-trait **shares** are a gate, not a per-player truth. |
| S9 | `pipeline/teleport_draft.py` matches Project Mu prospects onto Madden donor prospects and moves the donor's ratings to the target OVR. `teleport.py`/`teleport_draft.py` are `OBSOLETE_FRESH_SAVE` (`PROJECT_SPEC.md:145,147`). | The donor exists only because Project Mu had no ratings and could not create rows. Both reasons are gone. |
| S10 | `tools/madden_pilot/catalog.json` has 60 screens and none of them is a draft-class or file-list screen. `jobs.py:9847 JOBS` has no draft-class job. | Two new screens and one new job; the route is unknown until spiked. |
| S11 | `pipeline/watch_save.py:275 find_save_files(path, pattern="CAREER-*")` watches the saves folder. | A staged class file named `CAREER-…` would be snapshotted as a save. The fixed staging name must sit outside the pattern. |
| S12 | `pipeline/prospect_ratings.py` stores hidden native ratings per prospect; `load_save` reads the save's `draft_class` (reader_version ≥ 5). | After an import and a save, the class is read from the save with no screen work. Read-back is free. |
| S13 | `.gitignore:20` ignores `data/*` with explicit `!` exceptions. | Committing class files needs a `!data/draft/classes/` rule; portraits must stay ignored. |
| S14 | `docs/canonical_profiles/appearances/prompts/01_base.txt` is "remove the jersey, put the subject in a white t shirt"; the 10s/20s/30s Jack Crawford bases hold identity and tone. | The white-tee intermediate and the age editing already work in the cast pipeline; this plan applies the same look to players. |
| S15 | `headshots/audit_roster_portraits.py` gives real veterans their official ESPN photography and synthesises only invented players. | "A real person never gets an invented face" is already the repo's rule; this plan extends it to real draftees. |
| S16 | Measured 2026-12-14: ESPN's college roster API returns a distinct, resolvable headshot PNG for **98.4%** of 1,200 sampled athletes across twelve programmes (Georgia, LSU, Michigan, Ohio State, USC, James Madison, Alabama, Texas, Penn State, Boise State, Akron, Harvard); 94–100% per school, and LSU, Ohio State and Georgia 100/100. Requires a browser User-Agent (the default one gets 403). | Photo coverage is effectively complete, so generation is the fallback, not the norm. The collector is a direct API read. |
| S17 | CFB 27's per-player portrait is a render of the in-game model, not a photograph. | It is not a portrait source (JR, 2026-12-14); every generated face still comes from Project Mu's own passes. |

## 1. Scope

**In:**
- Class files kept in `data/draft/classes/`, committed, one per draft season, with a manifest.
- Atomic staging into the saves folder under one fixed name, asserted to be the only class entry, and asserted outside the `CAREER-*` watch pattern.
- A pilot job that selects the staged class through Madden's own import, at Week 1, before the season's board is read.
- Post-import read-back against the source manifest, in place of a screen-only proof.
- A measured "expected rookie class shape" and a gate that reports how an imported class differs from it.
- The offline class reader (`tools/draft_class_read.py`): the file format is understood enough to prove it is readable (`docs/reference/DRAFT_CLASS_FILE_FORMAT.md`), but decoding the rating order and the core fields is its own unit, added after this plan's waves. Until then, the shape gate is measured after an import.
- Portraits: a real player uses his own college photo and is never given an invented face; only CFB's fictional recruits and players with no obtainable photo get a generated one. Source resolution, normalisation, aging by class delta, review sheet, install as DDS with portrait-ID allocation.
- `BrowserBackend` so the free route is a backend choice, not a second pipeline.

**Out (non-goals):**
- Writing the class file. It is external (D1).
- Re-levelling ratings inside Project Mu. JR tunes the writer; this plan measures and refuses (D8).
- Deleting `pipeline/teleport.py` / `teleport_draft.py`. They are already marked for deletion under `AUDIT_LEDGER.md` §3b; this plan makes them unused, not removed.
- Flipping `step_rookie_headshots` to the new path. The PC season step is a follow-up once one class has been generated and reviewed on the free route (Q1).
- Women/teen coverage in the trait draw. The cast pipeline owns those characters; with no invented players, the trait draw has no new demographic requirement.
- Reading ESPN player pages or any school site. The roster API is enough (S16).

## 2. Design

### 2.1 Class storage

`data/draft/classes/` holds one file per draft season:

```
data/draft/classes/CAREERDRAFT-CFB2030        # the game's own name: no extension, CAREERDRAFT- prefix
data/draft/classes/CAREERDRAFT-CFB2030.manifest.json
```

PC-2 syncs the CFB dynasty saves into `Madden NFL 27/PC2 Saves/`, and the class files produced from them arrive in
`Madden NFL 27/saves/` as `CAREERDRAFT-CFB<season>` (2027, 2028 and 2029 are in the tree, measured 2026-12-14). A
short `cfb_<season>.<ext>` stem is also accepted if a writer emits one. `manifest.json` keys: `draft_season`, `file`, `sha256`, `bytes`, `writer` (free text), `writer_version`, `tuning_version`, `prospects` (count, when known), `created_at`. Written by whoever generates the class; `stage` refuses a class whose manifest is missing or whose `sha256` does not match the file.

A `README.md` in the folder states the naming rule and that a changed tuning means a new file and a re-import.

### 2.2 Staging

`tools/draft_class_store.py`:

- `source_path(season) -> Path` — `cfb_<season>.<ext>`; raises `SystemExit` when the season has zero or more than one candidate (ambiguous is refused, never guessed).
- `stage(season, saves_dir, src=None, dry_run=False, name=None) -> dict` — copies the source to `<saves_dir>/CAREERDRAFT-DRAFTCLASS` (`STAGED_NAME`: fixed, no season, so the list holds one entry and a screen reader has no year to misread, D9) through `<saves_dir>/.CAREERDRAFT-DRAFTCLASS.tmp` then `os.replace`. Returns `{source, target, sha256, bytes, dry_run}`. A class file already in the folder that this run did not write (PC-2's synced seasons, say) is named on stderr and **never deleted**.
- `assert_unwatched(name)` — raises when the staged name matches `CAREER-*` (S11).
- `verify(season, snapshot) -> dict` — compares `snapshot["draft_class"]` (name, count) against the manifest; returns `{ok, expected_count, actual_count, missing_names, extra_names}`. Names compare case- and punctuation-insensitively through `pipeline.load_save.normalize_player_name`.
- CLI: `python3 -m tools.draft_class_store stage --season 2030 [--saves DIR] [--src PATH] [--dry-run]`, `... verify --season 2030 --snapshot SNAP.json`.

### 2.3 The pilot import

Two catalogued screens and one job.

Read from `load_draft.mov` (JR's recording, 2026-12-14; full route and every label in `docs/reference/DRAFT_CLASS_IMPORT_FLOW.md`):

- **Entry.** The Week-1 `HUB_WEEKLY` row's first card is `WHICH ROOKIES WILL WE SEE IN APRIL'S DRAFT?`, with a `Delegate` (`Hold Q`) button and an **X** action chip. **X** opens the class screen. The card exists only before the season's class is settled; after an import it is gone.
- `DRAFT_CLASS_MENU` — tab chip `DRAFT CLASS`; three rows with the first highlighted: `KEEP AUTO GENERATED ROOKIES`, `SELECT FROM THE DOWNLOAD CENTER`, `IMPORT LOCAL FILE`; a description pane on the right; `A` SELECT, `B` BACK. The step presses down twice and `A` on `IMPORT LOCAL FILE`.
- `DRAFT_CLASS_FILES` — table with headers `FILE NAME | DATE | TYPE`, one row per class file (`CFB2027 | 12/11/2026 | Draft Class`), `X` LOAD FILE, `Y` DELETE FILE, `B` BACK. An empty list shows `NO FILES` and the step stops. **The displayed name drops the `CAREERDRAFT-` prefix**, so the staged fixed name shows as `DRAFTCLASS` and no year is on screen. Staging leaves one class file, so the table holds one row; a second row came from outside this run and the step stops rather than guessing.
- **Progress.** A black screen with a bottom banner `DRAFT CLASS IMPORT`, a bar, a percentage and `Importing N players. Please wait…`. There is **no overwrite confirmation** — LOAD FILE goes straight to the banner.
- **After.** The game returns to the draft board (`FAV | RANK | +/- | NAME | POS | AGE | PROJ | TALENT | SCOUTED % | ARCHETYPE | AWR | CAR`), and the hub's draft card is gone.

`select_draft_class(pilot, season, dry_run=False) -> dict`:

1. `draft_class_store.stage(season, save_dir)` — the game reads the folder when the list opens, so copying here is correct (D2). The staged name is `CAREERDRAFT-DRAFTCLASS`, which the list shows as `DRAFTCLASS`.
2. From the Week-1 hub, press the draft-class card's action (**controller X; the pilot's Space**) to open `DRAFT_CLASS_MENU`, move down twice and select `IMPORT LOCAL FILE`.
3. On `DRAFT_CLASS_FILES`, assert the table holds exactly one row (an empty table reads `NO FILES`); press **X** (pilot Space) on it.
4. Wait through the `DRAFT CLASS IMPORT … Importing N players` banner. There is no overwrite confirmation.
5. **The game opens the draft board itself.** A first-time franchise may draw a tutorial callout over it; **Space** dismisses it (JR, 2026-12-14), then **Back** to the scouting board and **Back** again to the hub, verifying each hop by its screen rather than repeating Back — Back on the hub opens the quit dialog.
6. Return `{season, staged, entries, selected, players: N, imported_at}`.

Registered as `JOBS["draft-class"]` and `python3 -m tools.madden_pilot draft-class --season N [--dry-run]`. `--dry-run` stages nothing, presses nothing and prints the route it would take.

The job is standalone, not folded into `advance`. JR or the orchestrator runs it at Week 1; folding it into `advance` waits until the route has run once for real (Q2).

### 2.4 Ordering and read-back

The import must land before the season's board is read, or the board holds Madden's generated class and `engines/scouting_engine.relink` withdraws the whole thing. So the rule is: **import → in-game save → snapshot → `load_save` → scouting**, and never the prospects read first.

Read-back is the snapshot route, not screen OCR (S12): after the import, force a savepoint, then `python3 -m tools.draft_class_store verify --season N --snapshot <snap>` compares the save's `draft_class` to the manifest. The three committed manifests carry `"prospects": null` because their counts are not known before an import, and `verify` refuses a manifest with neither a count nor names rather than passing silently; the first real import's `actual_count` is the count to record, after which `verify` runs normally. A mismatch stops the season run before scouting.

### 2.5 The shape gate

`engines/draft_class_shape.py` holds the expected shape as data, and `compare(rows)` reports:

- **Level** by pick band (1–8, 9–32, 33–64, 65–128, 129–256, undrafted): mean and sd of `overall_rating`, expected from `PRIOR_PICK_OVR` (S7) with a tunable sd per band.
- **Spread**: the class's own sd against the expected sd; too flat and too top-heavy are different failures.
- **Position shape**: mean OVR by position group against `POSITION_SCALE`, because matching the aggregate and flattening positions moves trade behaviour.
- **Dev shares**: share of Star / Superstar / X-Factor against `DEV_SHARES` (S8).
- **Physicals**: height and weight distributions by position group.
- **Self-consistency**: for every row, `ovr_weights.predict_ovr(doc, position, ratings)` within ±1 of the stored OVR (S6).

`rows` is a list of dicts — `{"name","position","pick","ovr","dev_trait","height","weight","age","ratings"}` — so the comparison is pure and testable.

CLI `python3 -m tools.draft_class_fit --draft-season 2030 [--json] [--db DSN]` reads the class read-only from `draft_prospects` (pick, position, OVR, height, weight, age), `players` (dev trait) and `scout_prospect_ratings` (ratings), prints the band table, the position table, the dev shares and one verdict per gate. It writes nothing.

The gate reports; it does not correct. A failing gate is JR's signal to re-tune the external writer, not a reason for Project Mu to move ratings (D8).

**Measured before an import (`docs/reference/DRAFT_CLASS_FILE_FORMAT.md`).** The class file is itself readable: `FBCHUNKS` + per-prospect records, 450 prospects, each with a JSON appearance blob, plain-string first/last name and hometown, and a ~61-byte value block that looks like a rating array. What is not yet established is the order of that block and where position, college, height, weight, age and dev trait sit. A small `tools/draft_class_read.py` that decodes a record into the same row dict `compare()` takes would let the gate run on a class the day it is generated, with no save and no PC; it is a follow-up unit, not part of this plan's waves.

### 2.6 Portrait sources

The primary supply is the player's own college photo. A real player is never given an invented face: `headshots/audit_roster_portraits.py` already applies that rule to real veterans, and this plan extends it to real draftees (NIL players). Only two kinds of player get a generated face:

- **CFB 27's fictional recruits.** They have no photo anywhere and no invented identity to protect — the dynasty invented the person, Project Mu only renders him.
- **A real player with no obtainable photo.** Coverage is close to complete, not partial: measured 2026-12-14 on ESPN's college roster API, 98.4% of 1,200 sampled athletes across twelve programmes carried a distinct, resolvable headshot PNG, LSU, Ohio State and Georgia were 100/100, and the misses are a handful per school (USC 94/100, Alabama 94/100). So the fallback exists but is the exception; the common case for a real player is a real photo, and the paid passes are only needed for fictional recruits and those few misses.

The population is every player who makes a roster, not only draft picks: `headshots/rookie_headshots.py:76 get_rookies_needing_headshots` already selects on experience 0 however the player arrived, so a UDFA gets a face by the same rule as a first-rounder. Within a class, the paid passes are therefore needed only for the fictional recruits and the few photo misses — real players who declare cost a fetch and an edit.

Source collection is a direct API read, not page scraping. The team list must be asked for whole — `teams?limit=2000` returns **763** schools, while `limit=400` truncates and silently drops 15 of 78 sampled FBS schools (measured 2026-12-14, U4), which would push real players to `generated` for no reason. `https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams/{id}/roster` lists up to 100 athletes with `id`, `fullName`, `position` and a `headshot.href` of the form `https://a.espncdn.com/i/headshots/college-football/players/full/{id}.png`. A browser User-Agent is required (the default one gets 403). A CFB player is matched to an ESPN athlete by normalised name plus team, with ambiguous names reported rather than guessed, the same way `pipeline/load_save.normalize_player_name` and the season-stat resolver already handle collisions.

**The photo's own date is unknown.** The API carries no capture date, and a fifth-year senior's photo may be several years old or taken at his previous school. `photo_year` therefore records the collection year (2026) as an estimate, and the aging delta carries roughly ±2 years of uncertainty. That is acceptable by design (D5): the portrait needs to read as the right age, not to be date-accurate. Collection is still time-sensitive, because a transfer or a roster rollover can take a photo down, so the archive taken now is the durable supply.

Portraits are cosmetic and replaceable. A missing `static/players/{id}.webp` falls back to a team-coloured initialed avatar on the site and a silhouette in game, and a portrait ID may be assigned at import with the image filled in later. The queue therefore never blocks advancing the canonical save, and a season's faces can be replaced without touching the save.

The 1,499 invented players who already have images keep them. This path applies to classes imported from here on.

`data/portraits/<player_key>/` (git-ignored) holds `source.<ext>`, `normalized.png`, `portrait.png` and `manifest.json`:

```
{"player_key", "name", "position", "pgid", "class_season",
 "source_kind": "photo"|"generated", "photo_year": 2026, "source_url"|"source_note",
 "route": "browser"|"openai"|"agy", "passes": [{"kind","years?","route","sha256"}], "prompt_sha256",
 "qa": {"eyeball": "ok"|"reject", "note": ""}, "portrait_id", "approved", "updated_at"}
```

`headshots/portraits/store.py`: `key_for(player)`, `load(key)`, `save(key, manifest)`, `iter_class(season)`, `set_qa(key, verdict, note)`.

`headshots/portraits/normalize.py`: `normalize_source_photo(img) -> Image` — head-and-shoulders crop on a canonical box using `headshots/facescan/landmarks.py` when a face is detected, else the alpha-box fallback, output 896×1152 RGBA. This is what makes an ESPN photo and a generated image interchangeable downstream.

`tools/portrait_sources.py collect --class-season N [--csv PATH] [--dry-run]` resolves each real player in the class to an ESPN athlete (roster API, browser User-Agent, normalised name plus team, ambiguous names reported), downloads the headshot once, normalises it and writes the source with a manifest row (`photo_year` = collection year). A player with no photo, no match or an ambiguous match stays `source_kind="generated"` with the reason in `source_note`; the CSV is an override for a player the API cannot resolve. `--dry-run` prints the plan and fetches nothing, so it cannot name an ambiguous athlete before a real run; ambiguity is reported on the run itself.

### 2.7 Routes

Route policy, per portrait and per pass:

| Pass | Route order | Why |
|---|---|---|
| Base face (invented only) | `browser` → `openai` | free first (D7); paid only when the free face is rejected twice |
| Age edit (real photos) | `browser` → `agy` | D5: aging works; use the free route |
| Jersey/tee swap | `browser` → `agy` | the swap is the cheap pass |
| Canonical characters | unchanged | `docs/canonical_profiles/appearances/` owns them |

`BrowserBackend` is the mechanism: `generate(prompt, ref_image, seed, size, config)` runs a configured command with the prompt on stdin (or argv), the reference image written to `config["ref_path"]`, waits for `config["out_dir"]` to produce one new image, and returns its bytes. `seed` is accepted and ignored (D6). Config keys: `command`, `timeout`, `out_dir`, `profile`, `prompt_flag`. Registered as `"browser"` so `get_backend("browser")` works like every other backend.

### 2.8 Aging

`age_delta(class_season, photo_year=2026) -> int` = `max(0, class_season - photo_year)`; `age_plan(delta, cap=4) -> list[int]` splits a delta into edits of at most `cap` years (`8 → [4, 4]`, `2 → [2]`, `0 → []`). Aging runs **once at entry** by the accumulated delta, not yearly. The 2026/2027 classes therefore need no aging at all, and risk lands only in the far classes (D5).

`headshots/portraits/passes.py` builds each pass's prompt from the manifest and a small template set, runs it through the route, and records every pass in the manifest (`passes`, `prompt_sha256`).

### 2.9 Review and install

`review.py` writes one HTML sheet per class: source beside result, with name, position, route, passes and an approve/reject control that writes `qa` back into the manifest. This is the acceptance gate (D6).

`install.py` takes approved portraits, converts through `headshots/portrait_converter.to_portrait` to 512² BC3, writes `data/headshots/dds/players/pack_<season>/` with a `portrait_manifest.csv` in the same shape `tools/coach_portrait_pack.py` writes for coaches, and allocates a portrait ID for any player without one from a free range, never reused. Real-player photos and their edits stay in `data/portraits/` and out of any distributed pack (R6).

### 2.10 What does not change

The coach plate path (`coach_headshots.py`, `jersey_plate.py` `garment="coach"`), the cast appearance sheets, `headshots/portrait_converter`, the served paths `static/players/{id}.webp` and `static/coaches/{key}.webp`, and the frontend fallback.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | The draft-class source menu and file list are not catalogued; the path to them is unknown, and the labels may be OCR-hostile. | Spike: `spike-look`/`spike-record` on a Week 1 franchise, then add both screens. | Hand JR the path once; then catalogue it. The job stays `--dry-run` until it has run for real. |
| R2 | The import may only persist on an in-game save, so read-back needs a savepoint. | Spike: import, save, snapshot, `verify`. | Fall back to the class-list screen as a weaker proof, and keep `verify` for the first real save. |
| R3 | The staged class file could match `CAREER-*` and be snapshotted by `watch_save` (S11). | `assert_unwatched` refuses it. | None; the name is fixed outside the pattern. |
| R4 | ESPN coverage is close to complete (98.4% measured) but not perfect, and a photo can be stale or from a previous school. | The collection pass reports found/missing/ambiguous per class, and `photo_year` carries the ±2-year uncertainty. | Missing players fall back to generated faces; a stale photo is aged by the class delta. |
| R5 | The browser route's quality is unmeasured from inside this repo; its throughput is ~20–60 s an image. | One class through the free route, reviewed on the U7 sheet. A rejected portrait goes back up the route order; two rejects move it to the paid pass. | Route order flips to paid first per player; the backend interface does not change. Throughput is handled by batching per class, not by a faster route. |
| R6 | Real people's photos in a distributed `.fbmod`. | Decide at install time; keep them in the git-ignored tree. | Portraits stay local; only generated faces ship. |
| R7 | The external writer's format, extension and manifest are unknown to this repo. | `stage` accepts any extension and refuses without a manifest. | Add the manifest writer to the external tool; Project Mu never parses the file. |
| R8 | The import may set `PLYR_PORTRAIT` itself, colliding with live players or the coach range. | Read `draft_class` portraits in the first snapshot. | Override at install with allocated IDs; never reuse. |
| R9 | ESPN's roster API caps at 100 athletes a team and its names collide (`same name, same team`). | The collector reports per-team counts and every ambiguous name. | A collision falls to the next candidate or to a generated face; nothing is guessed. |

**Spike first:** (1) catalogue the two screens and record the real route — 30 minutes on a Week 1 franchise; (2) import a known class, save, snapshot and run `verify` — proves R2 and R8. Neither touches the canonical save; do them on a `CAREER-TUNE-*` clone or a scratch copy. The browser route is not spiked separately (JR, 2026-12-14): it is judged by the first real class on the review sheet, and a rejected portrait falls back up the route order.

## 4. Tests (synthetic, no live DB)

- `tests/test_draft_class_store.py` — `source_path` refuses zero and two candidates; `stage` writes atomically and overwrites; a `CAREER-` name is refused; `verify` reports missing, extra and count mismatch through name normalisation; `--dry-run` writes nothing.
- `tests/test_pilot_draft_class.py` — a fake pilot walks the route in order; two entries on `DRAFT_CLASS_FILES` stops without a confirm press; `--dry-run` presses nothing and stages nothing; the job is listed in `JOBS`.
- `tests/test_draft_class_shape.py` — band assignment at the boundaries; a class on the expected curve passes; one 6 points high fails the level gate and leaves the spread gate passing; dev share above target fails; a row whose `predict_ovr` differs by more than 1 fails self-consistency; `--json` shape.
- `tests/test_portrait_store.py` — key stability across a rename; manifest round-trip; `iter_class` ordering; normalise produces 896×1152 and is idempotent; a missing photo yields `source_kind="generated"`; ESPN name resolution matches on normalised name plus team, reports an ambiguous name instead of picking one, and writes nothing on `--dry-run`.
- `tests/test_browser_backend.py` — a fake command that writes a PNG returns those bytes; a timeout raises; a command that writes nothing raises; `get_backend("browser")` returns the class; `seed` is accepted and ignored.
- `tests/test_portrait_passes.py` — `age_delta` and `age_plan` at 0/1/2/4/8; a mock backend records each pass in the manifest; a rejected pass records the rejection.
- `tests/test_portrait_review.py` — the sheet lists every portrait in a class; an approval writes `qa.eyeball="ok"`; a rejection writes the note.
- `tests/test_portrait_install.py` — approved portraits become 512² BC3; an unapproved one is skipped; IDs are allocated once and a second run allocates nothing; the manifest matches the coach pack's columns.

Run with `pytest -m "not integration" tests/test_draft_class_store.py tests/test_pilot_draft_class.py tests/test_draft_class_shape.py tests/test_portrait_store.py tests/test_browser_backend.py tests/test_portrait_passes.py tests/test_portrait_review.py tests/test_portrait_install.py`. No test reads or writes a live database.

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`, `AGENTS.md`.

### U1: Class store, staging and read-back

- **Owns:** `tools/draft_class_store.py` (new), `tests/test_draft_class_store.py` (new), `data/draft/classes/README.md` (new), `.gitignore`
- **Reads:** `pipeline/watch_save.py:275`, `pipeline/load_save.py` (`normalize_player_name`), `pipeline/save_reader/pc_save_reader.mjs`
- **Depends on:** none
- **Done when:** `python3 -m tools.draft_class_store stage --season 2030 --dry-run` prints source, target and sha256, and refuses with 0 or 2 candidates; a `CAREER-*` target is refused; `verify` compares a snapshot's `draft_class`.
- **Verify:** `pytest -m "not integration" tests/test_draft_class_store.py` green; `python3 -m tools.draft_class_store --help` exits 0.

### U2: Pilot draft-class selection

- **Owns:** `tools/madden_pilot/catalog.json`, `tools/madden_pilot/jobs.py`, `tools/madden_pilot/screens.py`, `tools/madden_pilot/__main__.py`, `tests/test_pilot_draft_class.py` (new)
- **Reads:** `tools/madden_pilot/jobs.py:9847` (`JOBS`), an existing job such as `verify_mods`, `docs/reference/MADDEN_PILOT.md` §5
- **Depends on:** U1
- **Done when:** `python3 -m tools.madden_pilot draft-class --season 2030 --dry-run` prints the route and presses nothing; the job appears in `JOBS`; both screens are in `catalog.json`; a stale second entry stops the step.
- **Verify:** `pytest -m "not integration" tests/test_pilot_draft_class.py` green; `python3 -m tools.madden_pilot --help` lists `draft-class`.

### U3: Rookie-class shape gate

- **Owns:** `engines/draft_class_shape.py` (new), `tools/draft_class_fit.py` (new), `tests/test_draft_class_shape.py` (new)
- **Reads:** `engines/trade_value.py:79,267`, `engines/ovr_weights.py:200`, `engines/progression.py:10`, `PROJECT_SPEC.md` §3.3c
- **Depends on:** none
- **Done when:** `compare(rows)` returns the six sections; the CLI prints them for a season from the database read-only; `--json` round-trips.
- **Verify:** `pytest -m "not integration" tests/test_draft_class_shape.py` green; `python3 -m tools.draft_class_fit --help` exits 0.

### U4: Portrait store, normalisation and source collection

- **Owns:** `headshots/portraits/__init__.py` (new), `headshots/portraits/store.py` (new), `headshots/portraits/normalize.py` (new), `tools/portrait_sources.py` (new), `tests/test_portrait_store.py` (new)
- **Reads:** `headshots/facescan/landmarks.py`, `headshots/portrait_converter/converter.py`, `headshots/rookie_headshots.py:33`
- **Depends on:** none
- **Done when:** a class's portraits round-trip through `store`; `normalize_source_photo` returns 896×1152 for a photo and for an alpha cutout; `portrait_sources collect` resolves ESPN athletes by normalised name plus team and reports ambiguous names, writes rows for the found and a `generated` row for each miss; `--dry-run` fetches nothing and writes nothing.
- **Verify:** `pytest -m "not integration" tests/test_portrait_store.py` green; `python3 -m tools.portrait_sources --help` exits 0.

### U5: BrowserBackend

- **Owns:** `headshots/local/backends.py`, `tests/test_browser_backend.py` (new)
- **Reads:** `headshots/local/backends.py:29,786,798`, `headshots/local/generator.py`
- **Depends on:** none
- **Done when:** `get_backend("browser", config)` returns a working backend; a fake command's PNG is returned byte-for-byte; a timeout and an empty output raise.
- **Verify:** `pytest -m "not integration" tests/test_browser_backend.py tests/test_local_headshot.py` green.

### U6: Portrait passes (age and swap)

- **Owns:** `headshots/portraits/passes.py` (new), `headshots/portraits/prompts.py` (new), `tests/test_portrait_passes.py` (new)
- **Reads:** `headshots/portraits/store.py` (U4), `headshots/local/generator.py`, `docs/canonical_profiles/appearances/prompts/01_base.txt`
- **Depends on:** U4, U5
- **Done when:** `age_plan` matches 0/1/2/4/8; a mock backend produces `normalized → aged… → portrait` and every pass is recorded.
- **Verify:** `pytest -m "not integration" tests/test_portrait_passes.py` green.

### U7: Review sheet

- **Owns:** `headshots/portraits/review.py` (new), `tests/test_portrait_review.py` (new)
- **Reads:** `tools/build_reviewer_html.py` for the sheet's shape, `headshots/portraits/store.py`
- **Depends on:** U4
- **Done when:** `python3 -m headshots.portraits.review --class-season N --out sheet.html` writes a sheet for a fixture class, and approve/reject write back to the manifest.
- **Verify:** `pytest -m "not integration" tests/test_portrait_review.py` green.

### U8: Install (DDS and portrait IDs)

- **Owns:** `headshots/portraits/install.py` (new), `tests/test_portrait_install.py` (new)
- **Reads:** `tools/coach_portrait_pack.py` (the pack and manifest shape), `headshots/portrait_converter/converter.py`, `docs/reference/MADDEN_COACH_RECORDS.md` §4.2 for the free-ID rule
- **Depends on:** U4, U7
- **Done when:** approved portraits land as 512² BC3 with a `portrait_manifest.csv`; an unapproved portrait is skipped; a second run allocates no new ID.
- **Verify:** `pytest -m "not integration" tests/test_portrait_install.py` green.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U3, U5 | — | Different files, no shared interface. The class store, the gate and the backend are each usable alone. |
| 2 | U2, U4 | U1 for U2 | U2 stages through U1's interface; U4 is independent but keeps wave 2 at two units. |
| 3 | U6, U7, U8 | U4, and U5 for U6; U4 for U7; U4+U7 for U8 | The portrait passes, the sheet and the install are the tail of the portrait chain. |

**File ownership check:**

| File | Unit |
|---|---|
| `.gitignore` | U1 |
| `data/draft/classes/README.md` | U1 |
| `engines/draft_class_shape.py` | U3 |
| `headshots/local/backends.py` | U5 |
| `headshots/portraits/__init__.py` | U4 |
| `headshots/portraits/install.py` | U8 |
| `headshots/portraits/normalize.py` | U4 |
| `headshots/portraits/passes.py` | U6 |
| `headshots/portraits/prompts.py` | U6 |
| `headshots/portraits/review.py` | U7 |
| `headshots/portraits/store.py` | U4 |
| `tests/test_browser_backend.py` | U5 |
| `tests/test_draft_class_shape.py` | U3 |
| `tests/test_draft_class_store.py` | U1 |
| `tests/test_pilot_draft_class.py` | U2 |
| `tests/test_portrait_install.py` | U8 |
| `tests/test_portrait_passes.py` | U6 |
| `tests/test_portrait_review.py` | U7 |
| `tests/test_portrait_store.py` | U4 |
| `tools/draft_class_fit.py` | U3 |
| `tools/draft_class_store.py` | U1 |
| `tools/madden_pilot/__main__.py` | U2 |
| `tools/madden_pilot/catalog.json` | U2 |
| `tools/madden_pilot/jobs.py` | U2 |
| `tools/madden_pilot/screens.py` | U2 |
| `tools/portrait_sources.py` | U4 |

## 7. Spec changes when built

- §2.20: replace the player generation description with the photo-first pipeline; retire the player plate and "Option B inpainting" text; keep the coach-plate subsection unchanged; correct the shirtless-Step-1 paragraph that is not in the code (S3).
- New §2.20a (or a `§2.9` subsection): the draft class import — class storage, staging, the pilot job, the ordering rule and the shape gate.
- §3.3c: the board now comes from the imported class; note that scouting follows the import.
- §4.4 / §2.21: the donor ratings note in the teleport description gains "retired for the draft path; the class supplies ratings".
- Repository Layout: `headshots/portraits/`, `tools/draft_class_store.py`, `tools/draft_class_fit.py`, `tools/portrait_sources.py`, `data/draft/classes/`; `headshots/local/backends.py` gains `BrowserBackend`.
- `.gitignore` rule for `data/draft/classes/`.

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | Flip the new portrait path into the PC season step now, or after one class has been reviewed? | After. Run it as a CLI on one class first; wire it when the route has a season behind it. |
| Q2 | Fold the import into `advance` immediately, or keep it a standalone job? | Standalone until it has run once for real at Week 1. An import inside the weekly advance is an irreversible action in a resumable job. |
| Q3 | If the class file sets `PLYR_PORTRAIT`, keep those IDs or override at install? | Keep them when they are stable and outside live players and the 5324–5484 coach range; override only where absent. R8 decides with the first snapshot. |

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | u1-draft-class-store | /home/jrereyi/mu-worktrees/u1-draft-class-store | merged | ea37d688 |
| U3 | 1 | u3-class-shape | /home/jrereyi/mu-worktrees/u3-class-shape | merged | 5f757211 |
| U5 | 1 | u5-browser-backend | /home/jrereyi/mu-worktrees/u5-browser-backend | merged | e0052cda |
| U4 | 2 | u4-portrait-store | /home/jrereyi/mu-worktrees/u4-portrait-store | merged | 70c9f62b |
| U7 | 3 | u7-review-sheet | /home/jrereyi/mu-worktrees/u7-review-sheet | merged | 4620df16 |
| U6 | 3 | u6-portrait-passes | /home/jrereyi/mu-worktrees/u6-portrait-passes | merged | 7aa41885 |
| U8 | 3 | u8-portrait-install | /home/jrereyi/mu-worktrees/u8-portrait-install | merged | 77fbf468 |
| U2 | 2 | u2-draft-class-job | /home/jrereyi/mu-worktrees/u2-draft-class-job | merged | 4a8c4fcb |
