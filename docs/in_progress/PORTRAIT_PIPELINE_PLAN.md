# Project Mu: In-Game Portrait Pipeline Plan (P8-15)

**Status:** in progress — offline waves 1–3 (U1–U6) built and on main (2026-12-16), audit-cp M-5204 findings fixed; U5's "Done when" (measured framing), Wave 0 (library dump, vanilla framing measurement, first import snapshot), U7 conditional (not built) and U8 / Wave 4 PC build-check-install-in-game-Mu Base remain owed to JR/PC, so the plan stays in `docs/in_progress/` (audit-cp F7). **JR answered Q1–Q8 on 2026-12-16 (see §8): Q1 yes (activate the production pipeline now; aging bands Q8 stay held); Q2 the pack is generated only when ALL portrait work is finished, then JR approves installation (no pack build/install until then; every Mu Base install needs JR); Q3 yes guarded expect-guard queue + CAREER-TUNE-* proof, prefer replace-in-slot when the import sets a stable ID; Q4 expanded to every-season regeneration and year-keyed headshot storage — designed in `docs/done/SEASONAL_PORTRAIT_PLAN.md`; Q5 pending JR's visual choice after the Wave-0 comparison sheet (legacy stays the install default, explicit `madden_portrait` refused while unmeasured); Q6 local only (real people's ESPN photos never in a released fbmod); Q7 real-player slots only (no shared generic slots); Q8 answered already (aging bands stay held).** OFFLINE; no PC, Madden or pack write in this session.
- **As built (wave 1):** U2 `tools/portrait_slots.py` also provides `inventory`, `--include-all`, `--dds-root`, `apply --dry-run/--out`; it never reassigns a reserved ID, so the optional `previous_holder` receipt field is omitted. U4 `tools/portrait_batch.py` also has `--backend NAME`; resume is a non-empty `passes` record or a canonical-cast marker plus an existing `portrait.png`, and live runs write `<portrait root>/review/batch_<season>_<UTC>.json`.
- **As built (wave 2):** U3 `headshots/portraits/install.py` adds `--library FILE --snapshot SNAP [--reserve FILE ...] [--limit N]` and `--slots FILE` (slots receipt JSON or pack CSV; also requires `--library`/`--snapshot`, refuses a changed slot without `--reassign`, and drops the old pack row/DDS on reassignment), refuses `--range` combined with either, writes the `slots_<season>.json` receipt on a real library install, and refuses `--snapshot`/`--reserve`/`--limit` outside their modes. U6 `tools/portrait_cast.py` adds a read-only `list` subcommand, `--canonical-root DIR` (fixtures/tests), `--class-season N` (required when the portrait has none), a real-PNG conversion for preview fallbacks, a `cast_stage` marker for the batch, and fills `position` only when the canonical profile markdown reliably names one; canonical masters are git-ignored locally so the real tree currently stages from `previews/*.webp`.
- **As built (wave 3):** U5 adds `headshots/portrait_converter/framing.py` with `FRAMING_PROFILES` (`legacy`, `madden_portrait`), `framing_profile`, `resolve_framing_profile`, `effective_framing`, `contact_sheet` + CLI `python3 -m headshots.portrait_converter.framing contact-sheet --out FILE --source IMG ... [--vanilla IMG]`; `frame_headshot`/`to_portrait` accept `frame_profile` with legacy output byte-identical when omitted; `install.py` keeps `frame_profile="legacy"` by default with `--frame-profile NAME` (`madden_portrait` explicit and refused while `measured` is False; audit-cp F3/M-5218). **`madden_portrait` constants are PROVISIONAL (NOT MEASURED):** headroom 0.17, side 0, bottom 0, height-basis scale, from `P8_15_ONE_PORTRAIT_SPIKE.md` §4 item 5; update `_PROVISIONAL_MADDEN_*` and flip `measured` in `framing.py` after the Wave-0 vanilla export measurement (measured on opaque 896x1152 chain output, R6/Q5). A side-by-side contact sheet was generated at `data/portraits/review/framing_contact_sheet.png` (git-ignored; vanilla column is a labelled placeholder until Wave-0 exports).
- **As built (audit-cp M-5218 fixes, 2026-12-16):** NEW-1 removed the opaque-input fallback (explicit `madden_portrait` refused while `measured` is False, mapping `measured: True` opt-in, legacy default kept); F9 `portrait_batch` derives route from registered backend when `--route` is omitted and refuses `openai`/`agy` routes with no registered backend; NEW-2 `portrait_pack` stores `season` and refuses cross-season/no-season recipe overwrite and a slug folder with digit `work/*.dds` but no recipe; NIT `portrait_cast` refuses a malformed existing `class_season` with `PortraitCastError`/exit 2 (`candidate_ids()` keeps its documented reader_version-gate skip; allocation asks enforce it).
- **As built (audit-cp M-5204 fixes, 2026-12-16):** F1 `--slots` requires `--library`/`--snapshot` and validates library/live/owner/reserve safety, `--reassign` replaces one CSV row; F2 snapshots require `coaches`, `meta.reader_version >= 8` and per-player `appearance.portrait_id` (`allow_no_coaches=True` only for fixtures); F3 legacy default; F4 cast `class_season`/real PNG/cast marker; F5 cross-class/pack duplicate IDs refused; F6 Q1–Q8 marked pending JR; F7 plan back in `docs/in_progress/`; F8 `portrait_pack.py` M-5131 F1–F4 fixed; F9 route/backend mismatch refused; NITs (golden legacy hashes, coach-block edges, inventory synopsis, unreadable-manifest fail-closed, explicit legacy-valued framing ratios, U4 count, cast `pgid` preserved).
- **Open (PC/JR, owed):** Wave 0 — `MmcHarness.exe ebx-dump` of `assetlibrary_playerportraits_brt` → `docs/reference/player_portrait_library.json`; export 3–5 vanilla portraits and measure framing (replace the provisional `madden_portrait` constants and produce the final JR contact sheet); first real draft-class import snapshot (answers R5/Q3 → decides U7). Wave 4 / U8 — one reviewed class/cast (batch → review sheet `mark`), `tools.portrait_pack build` → `mod_builder build`/`check` → install `Mu Test` → `CAREER-TUNE-*` `ROSTER_LIST`/`PLAYER_CARD` proof → `Mu Base` only with JR's go-ahead (Q2 cosmetic release receipt) → `docs/reference/P8_15_PORTRAIT_PIPELINE.md` + checklist row.
**Builds on:** PROJECT_SPEC §2.20, [`P8_15_ONE_PORTRAIT_SPIKE.md`](../reference/P8_15_ONE_PORTRAIT_SPIKE.md),
[`DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md`](../done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md) (built),
[`PORTRAIT_AGING_EXPLORATION.md`](../reference/PORTRAIT_AGING_EXPLORATION.md),
[`MADDEN_COACH_RECORDS.md`](../reference/MADDEN_COACH_RECORDS.md) §4.2,
[`V2_MASTER_PLAN.md`](../done/V2_MASTER_PLAN.md) §10, `docs/CLOSE_OUT_CHECKLIST.md` P8-15.

**Goal:** turn the passed one-portrait spike into a production pipeline that puts Project Mu's own faces
on Madden player cards, for the canonical characters and future imported draft classes, without inventing
new game IDs, touching the save blindly or shipping real people's photos.

**Answer to JR's question ("has in-game already been done?"):** the **one-portrait proof** is done — on
2026-12-07 `Mu_PortraitSpikeCoker.fbmod` replaced Jalen Coker's portrait (`plpo_CokerJalen`, ID `10036`)
from a `headshots/portrait_converter` 512×512 BC3 DDS and **PASSED in game** on `ROSTER_LIST` and
`PLAYER_CARD` (`P8_15_ONE_PORTRAIT_SPIKE.md` §1, §4). What does **not** exist yet is the production
path: the photo-first portrait data chain (`headshots/portraits/`, `tools/portrait_sources.py`) is built
offline, but it has never produced a real class, its ID allocation assumes arbitrary free numbers that the
game library cannot render, its framing differs from vanilla, and nothing turns a pack into a mod or
assigns a slot to a player. This plan closes those gaps.

**Delivers:**
- `tools/portrait_pack.py` — **built this session (safe offline step):** approved DDS pack + portrait library
  JSON → validated `tools.mod_builder` recipe (`texture-replace` ops, sorted, fail-closed, idempotent;
  `season` stored, cross-season/no-season recipe and no-recipe work DDS folder refused).
- `docs/reference/player_portrait_library.json` — the PC-generated `portrait_id -> game asset` map (5,365
  entries from `assetlibrary_playerportraits_brt`), committed once.
- `tools/portrait_slots.py` — existing-library-only slot allocator and inventory (never a new ID, never a
  live player/coach slot, never the coach block).
- `headshots/portraits/install.py` — library-aware allocation (`--library` / `--slots`), framing profile.
- `tools/portrait_batch.py` — resumable batch runner for `collect → passes → review`.
- `tools/portrait_cast.py` — brings approved canonical cast portraits into the portrait tree.
- `tools/player_portrait_assign.py` (conditional on Q3/R8) — guarded `PLYR_PORTRAIT` save-edit plan.
- `docs/reference/P8_15_PORTRAIT_PIPELINE.md` — the production run report, pack versions and in-game
  proof.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | Route 2 PASSED: `Mu_PortraitSpikeCoker.fbmod` (`74,041` B, build `3487916`) replaced `plpo_CokerJalen` ID `10036` via `tools.mod_builder` (`import-texture` BC3 → `BC7_UNORM` `512×512` `mips=1`, `export-mod`) in `Mu Test`; in-game proof on `CAREER-TUNE-PORT1` `ROSTER_LIST`/`PLAYER_CARD` (`P8_15_ONE_PORTRAIT_SPIKE.md:11-13,44-55`, run dir `data/pilot_runs/2026-12-07_032650_portrait_spike_coker/`). | The texture-replace mechanism, format and in-game surfaces are proven. Everything below uses the same route. |
| S2 | Route 1 (MyFranchise Tool custom portrait) is MFT-UI-only, 0 references to `.fbmod`/`ModData`/`Madden27` (`P8_15_ONE_PORTRAIT_SPIKE.md:11,31-38`). | UI-only; not a route for the game. |
| S3 | New/unindexed portrait IDs are **not supported**: `assetlibrary_playerportraits_brt` has 5,365 entries (`AssetId 0..14597`); a new ID needs a duplicated `ImageLibraryTexture` + blueprint/bundle + `AssetMetaList` entry (= R4, deferred, `P8_15_ONE_PORTRAIT_SPIKE.md:13,21-23`); `MmcHarness.exe` only replaces existing textures. | The `--range LO-HI` arbitrary allocator in `headshots/portraits/install.py:229-310` **cannot render in game** as-is. Production must allocate an **existing library AssetId** and map it to its asset path. |
| S4 | Player and coach portraits share one numeric space; 29 IDs overlap; coach block `5324-5484`; one collision with PlayerPortraits at `5355` (`P8_15_ONE_PORTRAIT_SPIKE.md:23`; `MADDEN_COACH_RECORDS.md:487-500`). `install.py:62,103-128,266-274` always refuses the coach block. | Slot allocation must read live player `PLYR_PORTRAIT` + coach `Portrait` from a snapshot, and the library file needs `blocked_ids` for collisions like `5355`. |
| S5 | Asset index offline lists `5,069` `ImageLibraryTexture` ebx under the portrait libraries (`3,468` root, `792` generic, `696` legends, `113` BTGPlayerportraits); the **AssetId → AssetName mapping is not in the repo** — only the spike's one asset path is (`data/mod_builds/portrait_spike_coker/recipe.json`, `build.log`). | One PC harness `ebx-dump` of the BRT is needed to build the library map; the map is then reusable offline. |
| S6 | Photo-first chain is built (`docs/done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md:1-10`): `headshots/portraits/store.py`, `normalize.py` (896×1152), `passes.py:169` (`run_passes` — base/age/swap bookkeeping), `review.py` (HTML sheet + `mark`), `install.py:229-360` (approved → 512² BC3 DDS + `portrait_manifest.csv`), `tools/portrait_sources.py` (ESPN collector, 98.4% coverage). | Source, normalize, passes, review and DDS install exist; no batch CLI for passes, no real class generated yet (Q1 of that plan: run as CLI on one class first). |
| S7 | Web headshots already exist for all 1,694 league players (`static/players/*.webp`); the canonical cast has generated and recorded `nfl_portrait_20s`/`nfl_portrait_30s` sheets (status.json provenance; JR's review is still the approval gate) for Crawford, Davis and Franklin (`docs/canonical_profiles/appearances/characters/{crawford,davis,franklin}/{status.json,previews/}` — Panthers jerseys; `sheet/` masters present locally, git-ignored). | Three populations to serve: canonical principals (already have faces), imported class rookies (photo or generated), existing real NFL veterans (EA official portraits already; no work). |
| S8 | `PLYR_PORTRAIT` stays unwritten (D8 2026-11-12 post-2034 pin, `OPEN_DECISIONS.md:192-201`; `PORTRAIT_AGING_EXPLORATION.md:23`). The draft-class import may set it itself (R8, `DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md:220,360`) — unknown until the first real snapshot. `save_writer.mjs` supports `players: [{pgid, set: {...}, expect}]` (`pipeline/save_reader/save_writer.mjs:8-24,264-320`), so the field is writable in principle; the coach pack is the push pattern (`tools/coach_portrait_pack.py:155-206`, `pipeline/league_office.py:2942-2990`). | First real import snapshot decides whether assignment needs a save write. If it does, it needs the same guarded queue/receipt discipline as the coach pack. |
| S9 | Framing differs from vanilla: converter defaults (5% headroom, 3% side) scale a wide 700×508 cutout by width (`y=145..512`), while vanilla `plpo_CokerJalen` spans `y=88..512` (~17% headroom, larger head) (`P8_15_ONE_PORTRAIT_SPIKE.md:56-57`); `install.py:353` calls `to_portrait` with defaults. | Portraits would show small and low in the medallion. Measure 3–5 vanilla exports and add a framing profile before shipping. |
| S10 | `tools/mod_builder/install.py:130-167` refuses `--pack "Mu Base"` unless the recipe version is a JR-frozen ledger version in `data/tuning/frozen.json` with an existing `report_path`. `Mu Base` is JR's play pack; `Mu Test` holds one mod at a time. | A cosmetic portrait pack cannot enter `Mu Base` under today's rule without a JR decision (Q2). |
| S11 | `headshots/rookie_headshots.py:223-232` still generates rookies through the old prompt path and writes `data/headshots/dds/rookies/<pid>.dds`, wired into `pipeline/weekly_capture.py:1058-1069` and `pipeline/watch_save.py:1746-1749`. | That old path stays until the new photo-first path has one reviewed class (Q1 of the done plan); this plan does not delete it. |
| S12 | P8-15 checklist row is `◐`, awaiting JR's visual review of the spike captures (`docs/CLOSE_OUT_CHECKLIST.md:68,512`). | JR's visual OK is still an open gate; the captures are in `data/pilot_runs/2026-12-07_032650_portrait_spike_coker/proof/`. |

---

## 1. Scope

**In:**
- A production, offline-checkable chain: source → normalize/passes → review → existing-library slot → DDS
  pack → mod_builder recipe → build/check → install → in-game check.
- The safe offline bridge **already built in this session** (`tools/portrait_pack.py` +
  `tests/test_portrait_pack.py`), documented in §2.4.
- The library map, slot allocator, batch runner, framing profile, cast-portrait ingest and (conditional)
  player portrait assignment queue.
- The PC steps and JR approvals each needs (library dump, vanilla texture export, pack build/install,
  in-game check).

**Out (non-goals):**
- Adding brand-new portrait IDs to `assetlibrary_playerportraits_brt` (R4; deferred, needs a new asset +
  blueprint/bundle + `AssetMetaList`).
- Portrait aging (Q2/Q3 of D8 are held, `OPEN_DECISIONS.md:198-204`); this plan assumes one portrait per
  player at the current age.
- Replacing EA's official portraits of real NFL veterans by default (optional only if JR asks).
- Court/recording/graphics work, presentation mods (P8-13) and dynamic crowd/ball/BCA.
- Wiring `step_rookie_headshots` to the new photo-first path (Q1 of the done plan: after one reviewed class).
- Editing real people's photos into a distributed public mod (see Q6 / R4 below).

---

## 2. Design

### 2.1 Which players

| Population | Source of face | Priority | Notes |
|---|---|---|---|
| Canonical principals — Trey'mane Davis, Ka'Von Franklin, George Crawford | Approved canonical appearance sheets `nfl_portrait_20s` / `nfl_portrait_30s` in `docs/canonical_profiles/appearances/characters/<slug>/` (Panthers jersey; fake people, publishable) | **First** | They converge on the Panthers 2032–2034; Whitfield (HC from 2034) goes through the existing coach portrait pack, and his 2026 backup-QB donor row (P7-08) can take the same slot if JR wants. |
| Imported draft-class rookies (2032+, and any class imported earlier) | `tools/portrait_sources.py collect`: ESPN college photo for real players (local-only, Q6), generated base for CFB fictional recruits and photo misses; `passes.run_passes` age/swap; review sheet + `mark` | **Second** (one class first) | 98.4% of sampled real athletes have a resolvable photo. A real player never gets an invented face. |
| Existing real NFL veterans (2026 base save) | Already have EA official portraits; web headshots exist in `static/players/` | Optional only | No work by default; replacing them would rewrite real players' likenesses into a mod (Q6). |
| Madden-generated fill-ins / generic shared slots | Shared generic IDs (about 600 around 3300–3950) | Only when assigned by the normal pipeline | Never overwrite a generic slot while other live players still point at it (would change all of them). |

### 2.2 The production chain

```
collect / cast sheet / existing webp
  → normalize_source_photo (896×1152)            [exists: normalize.py]
  → run_passes (base / age / swap, BrowserBackend) [exists: passes.py; batch CLI missing → U4]
  → review sheet + `review mark --ok`             [exists: review.py; human gate]
  → slot allocation against the game library      [NEW → U2, U3]
  → install: 512² BC3 DDS + portrait_manifest.csv [exists: install.py; library-aware + framing → U3/U5]
  → recipe: pack + library JSON → recipe.json     [NEW, built: tools/portrait_pack.py, §2.4]
  → mod_builder build + check                     [exists; PC harness]
  → install into Mu Test → in-game check → Mu Base [JR go-ahead; Q2]
  → PLYR_PORTRAIT assignment only if the class import does not set it [conditional → U7]
```

The pack is **cumulative**: one mod (suggested slug `portrait_pack_<season>` for a class or
`portraits_release_<N>` when several seasons are combined) is rebuilt from the current approved slot
manifest, so it always carries one consistent texture per live slot; a newer release replaces the earlier
mod's version (never two mods claiming the same slot). Every pack write is JR's call and gets a board
NOTICE with the version and receipt.

### 2.3 Portrait library map (PC-produced, committed)

`docs/reference/player_portrait_library.json`:

```json
{
  "source": "assetlibrary_playerportraits_brt, MmcHarness.exe ebx-dump, game build 3491796",
  "blocked_ids": [5355],
  "assets": {
    "10036": "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/plpo_CokerJalen"
  }
}
```

- Produced **once on PC-1** by dumping `assetlibrary_playerportraits_brt` with `MmcHarness.exe ebx-dump`
  and resolving each `AssetName` to its `content/ui/ImageAssetLibraries/.../PlayerPortraits/assets/...`
  path in `data/mod_builds/_index/madden27_assets.sqlite` (5,069 `ImageLibraryTexture` names; `plpo_*` and
  `btgpp_*`). `blocked_ids` starts from `5355` and every ID a coach uses (from a `CAREER-MUBASE`/canonical
  snapshot); the allocator also enforces the live snapshot.
- The file is read by `tools/portrait_pack.py` (built) and `tools/portrait_slots.py` (U2). It never
  asserts new IDs, only existing entries.

### 2.4 Safe offline step built this session — `tools/portrait_pack.py`

`python3 -m tools.portrait_pack build --season 2030 --library FILE [--slug S] [--version V] [--title T]
[--description D] [--dds-root DIR] [--build-root DIR] [--dry-run]`

- Reads `data/headshots/dds/players/pack_<season>/portrait_manifest.csv` (from `install.py`) and the
  library JSON (`assets` mapping or list, optional `blocked_ids`).
- **Fail-closed before any write:** positive integer `portrait_id`; plain `.dds` filename that exists in
  the pack; 512×512 `BC3`/`DXT5` header via the real converter parser; asset present in the library; not in
  coach block `5324-5484`; not in `blocked_ids`; no duplicate ID; no duplicate asset path. Any failure
  raises `PortraitPackError` naming the rows and writes nothing.
- On success writes only `<build_root>/<slug>/work/<portrait_id>.dds` (byte copies) and
  `<build_root>/<slug>/recipe.json` with `route: "harness"` and one `texture-replace` op per portrait,
  sorted by ID, validated through `tools.mod_builder.recipe.validate`. Idempotent (second run `changed:
  false`, no byte rewritten); `--dry-run` writes nothing.
- **Never** calls the harness, `mod_builder build` or `install`, and never writes an `.fbmod`. The PC
  build remains `python3 -m tools.mod_builder build <slug>` → `check` → `install` with JR's go-ahead.
- Tests: `tests/test_portrait_pack.py` (8 tests, offline, real 512² BC3 DDS from the pure-Python converter).

### 2.5 Existing-library slot allocation (U2/U3)

The game can only show an existing `assetlibrary_playerportraits_brt` entry. Replace `install.py`'s
"lowest free integer of `--range`" for production with an **allocator that picks existing library IDs**:

- Inputs: library JSON, a save snapshot (`players[].appearance.portrait_id`, `coaches[].portrait` — reader
  already exports both: `pc_save_reader.mjs:515,251`), IDs reserved by existing portrait manifests and
  earlier pack manifests, coach block + `blocked_ids`.
- Candidate slots = library AssetIds that are **not referenced by any live player or coach**, **not** a
  shared generic ID still referenced, and not in the shared-coach collisions. Retired real players' slots
  become eligible once no live player references them (the 2026 save has 3,325 live players on 3,038
  unique IDs; the CPU years free many). A slot is never shared by two live players; a retired slot may be
  reused by a later player only if the cumulative pack replaces it and no live player still points at it.
- Output: one `portrait_id` per player written back to `data/portraits/<key>/manifest.json` (existing
  `store.save`), plus a `slots_<season>.json` receipt `{portrait_id, asset_name, asset_path, player_key,
  pgid?, previous_holder?}`.
- `install.py` gains `--library FILE` (or `--slots FILE`): with it, allocation may only pick IDs present in
  the library and valid for that snapshot; without it the existing behaviour is unchanged (existing tests
  pass). The pack builder (built) is the second guard: any unmapped ID fails the recipe.
- **Audit-cp F1/F2/F5:** `install --slots` requires `--library` and `--snapshot`, validates every slot
  against library membership, `blocked_ids`, the coach block, generic assets, live players/coaches and
  IDs carried by another key/class/pack, refuses an ID change without `--reassign`, and drops the old
  pack row/DDS on reassignment. A snapshot must carry `coaches`, `meta.reader_version >= 8` and every
  player's `appearance.portrait_id`; unreadable manifests fail closed instead of losing reservations.
- `tools/portrait_slots.py plan --season N --library FILE --snapshot SNAP [--reserve FILE] [--limit N]
  [--json]` prints assignments without writing; `apply` writes allocations to the portrait manifests.
  Tests: `tests/test_portrait_slots.py`.

### 2.6 Framing profile (U5)

The spike showed the Mu cutout sits smaller and lower than vanilla. Before a production pack:

1. PC offline step (no game launch): export 3–5 vanilla player portraits (`MmcHarness.exe export-texture
   <asset> work/<name>.dds`, e.g. `plpo_CokerJalen`, one generic, one retired veteran) and measure the
   opaque/head bounding box on 512².
2. Add a framing profile to `headshots/portrait_converter` / `install.py` (for example
   `frame_profile="madden_portrait"`: headroom ~0.17, head scale matched to the measured median) selected
   by a unit test over a synthetic cutout and by a side-by-side PNG contact sheet for JR.
3. No change to the default converter arguments used elsewhere (`coach_headshots`, `rookie_headshots`)
   unless the same profile is wanted there. Re-check one in-game capture against vanilla.
4. **Audit-cp F3 / M-5218 NEW-1:** `install.py` keeps `legacy` as the default until Wave 0
   measures and flips `measured=True`; `madden_portrait` is explicit and refused with
   `ValueError` while `measured` is False (a mapping asserting `measured: True` is the only
   opt-in). No opaque-input fallback: when measured, it frames the chain's opaque 896x1152
   output with its own geometry; Wave 0 must measure on that opaque shape (R6/Q5).

### 2.7 Batch runner (U4)

`tools/portrait_batch.py run --class-season N [--only KEYS] [--route NAME] [--backend-config
JSON] [--backend NAME] [--dry-run] [--limit N]`: loops `store.iter_class` → `passes.run_passes` with resume (a portrait with
a complete `passes` record and `portrait.png` is skipped), records failures per key without aborting the
class, writes a run log under `data/portraits/review/`, and then reminds the reviewer to run
`review sheet` + `mark`. Does not approve anything itself; review stays human (D6). Tests:
`tests/test_portrait_batch.py` with a fake generator, no network/GPU.

### 2.8 Canonical cast ingest (U6)

`tools/portrait_cast.py stage --character davis --stage nfl_portrait_20s --key pg<pgid> [--dry-run]` copies
an approved appearance sheet PNG (`sheet/<slug>_nfl_portrait_<label>.png`, or the committed `previews/*.webp`
if the master is absent) into `data/portraits/<key>/portrait.png` with a manifest row
`source_kind: generated`, `source_note: docs/canonical_profiles/appearances/...`, `approved` still false
until JR marks it on the review sheet. It never edits the canonical appearance tree. Tests:
`tests/test_portrait_cast.py` with fixture manifests.

### 2.9 `PLYR_PORTRAIT` assignment (U7, conditional on Q3/R8)

If the first real draft-class import sets `PLYR_PORTRAIT` to a stable ID outside live players and the coach
block, the pipeline needs **no save write**: the class player already points at the slot the pack replaces.
If it does not (or points at a shared generic), a guarded assignment queue mirrors the coach pack:

- Tool `tools/player_portrait_assign.py plan|apply --pack <manifest> --snapshot SNAP --save <CAREER-TUNE-*>
  [--dry-run]`: for every packed player whose live `PLYR_PORTRAIT != slot`, builds `save_writer.mjs`
  `players: [{pgid, set: {"PLYR_PORTRAIT": slot}, expect: <identity guard>}]`; refuses a pgid that has
  been recycled onto another person or is not in the snapshot; trial on a `CAREER-TUNE-*` clone first with
  read-back; never touches `CAREER-MUBASE`/`CAREER-MU2026` without JR's go-ahead. Tests:
  `tests/test_player_portrait_assign.py` (planner/guard only, no live DB or save).
- Once the route has run, it can move behind the league office like `_portrait_updates`
  (`pipeline/league_office.py:2942-2990`), or stay a one-off per pack.

### 2.10 Pack release, install and in-game check (U8)

1. `tools.portrait_pack build` (offline) → `python3 -m tools.mod_builder build <slug>` (PC harness, ~2 min
   a call, 13–47 s boot each; import-texture DDS_BC3 → BC7_UNORM 512² mips 1) → `check` (`ok: true`,
   encrypted payloads only).
2. Install to **`Mu Test`** first (`--pack "Mu Test"`, JR's go-ahead; backups manager_config; Mod Manager
   closed). Launch `CAREER-TUNE-*` clone with the pilot; capture `ROSTER_LIST` and `PLAYER_CARD` (and an
   on-field/presentation surface if JR wants) into a pilot run proof dir; compare against vanilla.
3. Only then **`Mu Base`** — needs Q2's answer; every pack change posts a board NOTICE with the version,
   sha256, files changed and `manager_config.backup-...-before-mu-base.json` path.
4. Update `docs/reference/P8_15_PORTRAIT_PIPELINE.md` (pack version, library map hash, slot table, proofs),
   the P8-15 checklist row (after JR's review) and `PROJECT_SPEC.md` §2.20.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | AssetId→AssetName map not in repo; the BRT dump needs PC-1 and the right build (`3491796`). | Wave-0 PC step: `ebx-dump` + match names in the asset index; commit JSON; sanity-check `10036 -> plpo_CokerJalen`. | No pack can map IDs; slot allocation stays blocked until the dump exists. |
| R2 | A new allocated ID may not render (R4); a shared generic slot would change several players. | Allocator only picks existing, unreferenced entries; pack builder refuses unmapped IDs; one-portrait spike proved replace-in-existing-slot. | Restrict to retired real-player slots; never overwrite a slot a live player still uses. |
| R3 | Coach/player portrait collisions (29 overlaps; `5355`). | `blocked_ids` from the dump + live snapshot in the allocator; `install.py` refuses coach block; pack builder refuses blocked IDs. | A coach face could be overwritten; stop and reallocate the ID. |
| R4 | Real people's photos (ESPN college photos, real veterans) in a distributed `.fbmod` are a likeness/licensing problem (R6 of done plan; terms personal/non-commercial). | Keep real photos in git-ignored `data/portraits/`; release packs only generated faces / canonical fictional cast unless JR rules otherwise (Q6). | Ship only generated/canonical faces; rebuild the pack without real photos. |
| R5 | First real draft-class import may set `PLYR_PORTRAIT` itself (R8) or not; assignment may need a save write. | First import snapshot read (PC) answers Q3/R8; `player_portrait_assign` is conditional on it. | Stay replace-in-slot only, or add the guarded assignment queue (U7). |
| R6 | Framing still looks small/low vs vanilla. | Export 3–5 vanilla portraits on PC, measure bbox; framing profile + visual check. | Tune headroom/scale constants; no schema change. |
| R7 | `Mu Base` install gate refuses cosmetic builds (S10). | Q2 decision: a JR-approved cosmetic release receipt, or a frozen version entry, or a separate pack. | Keep the pack in `Mu Test` until JR decides; nothing in `Mu Base` changes silently. |
| R8 | Batch passes cost/quota/quality on the free browser route is unmeasured (R5 of done plan). | One class through `tools/portrait_batch.py`, reviewed on the sheet; rejected portraits go up the route order. | Route order flips to paid first; the chain is unchanged. |
| R9 | Game updates (build `3491796` and later) can drop or move portrait assets. | Rebuild the library map on a build update; `mod_builder check`/in-game launch; same as dynamic presentation. | Rebuild map/pack at the new build; keep old build's pack/receipt. |
| R10 | Slot reuse across seasons can make an old pack show the wrong face in a re-assigned slot. | One cumulative pack rebuilt from the current slot manifest each release; never reuse a slot while referenced. | Rebuild a cumulative pack; verify slot table in receipt. |

**Spike first (PC-1, no game launch, ~15 min):** `MmcHarness.exe ebx-dump` the player-portrait BRT → match
names in the asset index → write `docs/reference/player_portrait_library.json`; export 3 vanilla portrait
DDS for framing measurement. If the dump cannot be done offline, stop before U2/U3.

---

## 4. Tests (synthetic, no live DB)

- `tests/test_portrait_pack.py` — **built:** valid recipe/work DDS, idempotent second run, dry-run writes
  nothing, unmapped ID refused, coach range/blocked IDs refused, duplicate ID/asset refused, wrong-size or
  missing/escaping DDS refused, library list form, `MU_MOD_BUILDS` root, CLI help/dry-run/exit codes.
- `tests/test_portrait_slots.py` — candidate slots only from library entries not used by live players/coaches;
  coach block, `blocked_ids`, shared generic IDs and reserved IDs refused; retired slot eligibility; stable
  assignment; plan writes nothing; apply writes manifests.
- `tests/test_portrait_install.py` (extended) — `--library`/`--slots` only allocates library IDs; existing
  default behaviour unchanged; framing profile produces expected 512² BC3 header/content box.
- `tests/test_portrait_batch.py` — resume skips complete portraits; a failing pass records the key and does
  not stop the class; `--dry-run` writes nothing; fake generator only.
- `tests/test_portrait_cast.py` — fixture cast manifests copy the right sheet/preview into the right key;
  manifest fields and `approved=false`; never edits the canonical tree.
- `tests/test_player_portrait_assign.py` — plans `PLYR_PORTRAIT` set edits only for mismatched packed
  players; refuses recycled/absent pgids; identity guard present; dry-run writes nothing.

Run with `pytest -m "not integration" tests/test_portrait_pack.py tests/test_portrait_slots.py
tests/test_portrait_install.py tests/test_portrait_batch.py tests/test_portrait_cast.py
tests/test_player_portrait_assign.py`. No test reads or writes a live database or opens a save.

---

## 5. Work breakdown

Shared files (orchestrator only): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: Pack → recipe bridge (DONE this session)

- **Owns:** `tools/portrait_pack.py` (new), `tests/test_portrait_pack.py` (new)
- **Done when:** `python3 -m tools.portrait_pack build --season N --library FILE --dry-run` prints the plan;
  real pack writes a validated recipe; all tests green. **Landed by `portrait-pipeline` 2026-12-16.**
- **Verify:** `pytest -m "not integration" tests/test_portrait_pack.py` → 8 passed.

### U2: Library map and slot allocator

- **Owns:** `tools/portrait_slots.py` (new), `tests/test_portrait_slots.py` (new)
- **Reads:** `tools/portrait_pack.py` (`load_library`), `headshots/portraits/install.py`,
  `headshots/portraits/store.py`, `pipeline/save_reader/pc_save_reader.mjs:515,251`,
  `docs/reference/MADDEN_COACH_RECORDS.md` §4.2
- **Depends on:** none (fixture library JSON); PC library dump for real use
- **Done when:** `plan` prints eligible existing-library slots without writes; `apply` writes portrait IDs
  into the class manifests; every refusal (coach block, blocked_ids, generic shared, reserved, outside
  library) is tested.
- **Verify:** `pytest -m "not integration" tests/test_portrait_slots.py` green.

### U3: Library-aware install

- **Owns:** `headshots/portraits/install.py`, `tests/test_portrait_install.py`
- **Reads:** U2's allocator interface; `headshots/portraits/install.py:229-360`
- **Depends on:** U2
- **Done when:** `install --library FILE` (or `--slots FILE`) allocates only eligible existing-library
  IDs; without it, current behaviour and tests stay unchanged; a coach/blocked ID is refused.
- **Verify:** `pytest -m "not integration" tests/test_portrait_install.py tests/test_portrait_pack.py` green.

### U4: Batch runner for the portrait chain

- **Owns:** `tools/portrait_batch.py` (new), `tests/test_portrait_batch.py` (new)
- **Reads:** `headshots/portraits/passes.py:169`, `headshots/portraits/store.py`, `headshots/local/backends.py:781`
- **Depends on:** none
- **Done when:** `run --class-season N` processes a fixture class with a fake generator, resumes past done
  keys, records failures, writes no approvals; `--dry-run` writes nothing.
- **Verify:** `pytest -m "not integration" tests/test_portrait_batch.py` green.

### U5: Framing profile

- **Owns:** `headshots/portrait_converter/converter.py` (or a small `framing.py`), `headshots/portraits/install.py`,
  `tests/test_portrait_framing.py` (new) — coordinate with U3 on `install.py` (different lines only; U5
  after U3 in a later wave)
- **Reads:** `P8_15_ONE_PORTRAIT_SPIKE.md:56-57`, measurements from the Wave-0 vanilla export
- **Depends on:** Wave-0 vanilla export + U3
- **Done when:** the measured profile puts the head at the vanilla headroom (~17%) and scale; synthetic
  cutout test pins the bbox; contact sheet produced for JR.
- **Verify:** `pytest -m "not integration" tests/test_portrait_framing.py tests/test_portrait_converter.py`
  green.

### U6: Canonical cast portrait ingest

- **Owns:** `tools/portrait_cast.py` (new), `tests/test_portrait_cast.py` (new)
- **Reads:** `docs/canonical_profiles/appearances/characters/*/{manifest,status}.json`, `headshots/portraits/store.py`
- **Depends on:** none
- **Done when:** `stage --character davis --stage nfl_portrait_20s --key pg<pgid>` copies the approved sheet
  into the portrait tree with `source_note` and `approved=false`; dry-run writes nothing; canonical tree
  untouched.
- **Verify:** `pytest -m "not integration" tests/test_portrait_cast.py` green.

### U7: Guarded `PLYR_PORTRAIT` assignment (conditional)

- **Owns:** `tools/player_portrait_assign.py` (new), `tests/test_player_portrait_assign.py` (new)
- **Reads:** `pipeline/save_reader/save_writer.mjs:8-24,264-320`, `tools/coach_portrait_pack.py:155-206`,
  `pipeline/league_office.py:2942-2990`
- **Depends on:** first real import snapshot (R5/Q3); only built if that snapshot shows assignment is needed
- **Done when:** `plan` emits guarded `players` set edits only for mismatched packed players and refuses
  recycled/absent pgids; `--dry-run` writes nothing; a clone proof is recorded before any canonical save.
- **Verify:** `pytest -m "not integration" tests/test_player_portrait_assign.py` green.

### U8: Release pack, in-game check and docs

- **Owns:** `docs/reference/P8_15_PORTRAIT_PIPELINE.md` (new), `docs/reference/player_portrait_library.json`
  (new, PC-produced; owned by this unit), `docs/CLOSE_OUT_CHECKLIST.md` P8-15 row
- **Reads:** `docs/reference/MOD_BUILDING.md`, `docs/reference/MADDEN_PILOT.md`,
  `docs/reference/P8_15_ONE_PORTRAIT_SPIKE.md`
- **Depends on:** U1–U6, PC library dump, Q2/Q3/Q6 answers
- **Done when:** one cumulative pack builds and `check` passes; `Mu Test` proof captured on
  `ROSTER_LIST`/`PLAYER_CARD`; `Mu Base` installed only with JR's go-ahead and Q2's route; report and
  checklist updated.
- **Verify:** `python3 -m tools.mod_builder check <slug>` → `ok: true`; pilot proof dir named in the report.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 0 (PC, no game launch) | library dump → `docs/reference/player_portrait_library.json`; 3–5 vanilla portrait exports; first real import snapshot (when an import has run) | — | Answers R1/R6/R5 before offline units depend on them |
| 1 (offline) | U1 (done), U2, U4 | — | Different files, no shared interface; each usable alone |
| 2 (offline) | U3, U6 | U2 for U3 | Library-aware install and cast ingest; disjoint files |
| 3 (offline) | U5; U7 only if the snapshot needs it | U3 for U5; R5 answer for U7 | Framing after install; assignment behind the snapshot answer |
| 4 (PC + JR) | U8: batch one class/cast → review `mark` → build → `check` → `Mu Test` → in-game proof → `Mu Base` | U1–U6; JR's go-ahead; Q2 | One pack release at a time |

**File ownership check:**

| File | Unit |
|---|---|
| `tools/portrait_pack.py`, `tests/test_portrait_pack.py` | U1 (done) |
| `tools/portrait_slots.py`, `tests/test_portrait_slots.py` | U2 |
| `headshots/portraits/install.py` | U3, then U5 (same file — sequential waves, not parallel) |
| `tests/test_portrait_install.py` | U3 |
| `tools/portrait_batch.py`, `tests/test_portrait_batch.py` | U4 |
| `headshots/portrait_converter/converter.py` (or `framing.py`), `tests/test_portrait_framing.py` | U5 |
| `tools/portrait_cast.py`, `tests/test_portrait_cast.py` | U6 |
| `tools/player_portrait_assign.py`, `tests/test_player_portrait_assign.py` | U7 |
| `docs/reference/P8_15_PORTRAIT_PIPELINE.md`, `docs/reference/player_portrait_library.json`, `docs/CLOSE_OUT_CHECKLIST.md` | U8 |

---

## 7. Spec changes when built

- §2.20: add the production in-game chain: the portrait library map, existing-library slot allocation (no
  new IDs until R4), `tools/portrait_pack.py` recipe bridge, batch runner, framing profile, cast ingest,
  the guarded `PLYR_PORTRAIT` assignment queue if U7 is built, and the pack release/in-game check.
- Repository Layout: `tools/portrait_pack.py`, `tools/portrait_slots.py`, `tools/portrait_batch.py`,
  `tools/portrait_cast.py`, `tools/player_portrait_assign.py`, `docs/in_progress/PORTRAIT_PIPELINE_PLAN.md`,
  `docs/reference/P8_15_PORTRAIT_PIPELINE.md`, `docs/reference/player_portrait_library.json`, new test files.
  **This session added the layout entries for `tools/portrait_pack.py`, `tests/test_portrait_pack.py` and
  this plan.**
- `docs/CLOSE_OUT_CHECKLIST.md` P8-15 row: after JR's visual review and the first production pack proof,
  record the release and what is still post-2034 (aging Q2/Q3).

---

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | Does your 2026-12-16 "also do … in game portraits" supersede the 2026-11-12 "portraits post-2034" pin (`OPEN_DECISIONS.md:192`) and activate the production pipeline now? | **JR 2026-12-16: YES** — activate the production portrait pipeline now; aging bands Q2/Q3 (Q8) stay held as previously answered. |
| Q2 | How does a cosmetic portrait pack enter `Mu Base` when `tools/mod_builder/install.py:130-167` allows only a JR-frozen tuning-ledger version with a receipt? | **JR 2026-12-16: the portrait pack is generated only when ALL portrait work is finished; tell JR it is done and he approves its installation.** No pack build/install until then; every `Mu Base` install needs JR's approval. Keep the tuning freeze rule untouched. |
| Q3 | If the first draft-class import does not set `PLYR_PORTRAIT` correctly, may Mu write `PLYR_PORTRAIT` through the guarded queue (clone proof first, receipt protocol)? | **JR 2026-12-16: YES** — for the first real import that does not set `PLYR_PORTRAIT` correctly, use the guarded `expect`-guard queue and a `CAREER-TUNE-*` clone proof first; prefer replace-in-slot if the import sets a stable ID. |
| Q4 | Which players first in the production pack? | **JR 2026-12-16: expanded** — portraits are regenerated **every season**: jersey swaps, continuity-aware hair/facial-hair changes, jewelry reroll gated by position/overall/popularity/personality, and the canonical age-up policy; base headshots from the CFB saves already discussed; local ComfyUI preferred else Antigravity subscription with Nano Banana 3 (no paid API tokens); per-season Madden restart acceptable; year-keyed headshot storage. Design: [`SEASONAL_PORTRAIT_PLAN.md`](../done/SEASONAL_PORTRAIT_PLAN.md). |
| Q5 | Match vanilla framing (~17% headroom, larger head) or keep the converter's 5% / smaller framing? | **JR 2026-12-16: show both options** (a player with vanilla framing and one with the smaller framing); `portrait-wave0-pc` produced the comparison sheet (`docs/reference/PORTRAIT_WAVE0_MEASUREMENTS.md`; `C:\Users\jrere\Documents\MuPortraits\framing_vanilla_vs_smaller.png`, `eaeea63d`). **Pending JR's visual choice**; keep `legacy` as the install default and refuse explicit `madden_portrait` while unmeasured. |
| Q6 | Are real people's ESPN photos (college photos, real veterans) allowed in a released `.fbmod`, or local-only? | **JR 2026-12-16: local only** — real people's ESPN photos never in a released `.fbmod`. |
| Q7 | Slot reuse: retired real-player slots only, or also generic slots? | **JR 2026-12-16: real-player slots** (retired real-player slots only; no shared generic slots). |
| Q8 | Q2/Q3 of D8 (aging bands, do real veterans age) — stay held? | **JR 2026-12-16: answered already — stay held.** (The seasonal plan's canonical age-up policy uses the canonical appearance-sheet age bands, not the held D8 experiment.) |

**JR's answered record (2026-12-16):** the paragraph that stood here as orchestrator-19 / execute-portraits recommended defaults pending JR is superseded by the answers above and the matching record in `docs/reference/OPEN_DECISIONS.md` D8. Q1 supersedes the 2026-11-12 post-2034 pin for the production portrait pipeline only; Q8 leaves D8 Q2/Q3 held. Q4's seasonal expansion is planned in `docs/done/SEASONAL_PORTRAIT_PLAN.md` (offline waves U1–U5 built and on main 2026-12-17; U6 PC/JR sample run and gated pack build/install owed to JR).

---

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | — | — | — | built before this session (`portrait-pipeline`, deepseek-v4.1-flash), 2026-12-16: `tools/portrait_pack.py` + `tests/test_portrait_pack.py`; 8 tests pass; PROJECT_SPEC layout entry added | pre-plan commit |
| U2 | 1 | `u2-slots` | `.claude/worktrees/u2-slots` | `tools/portrait_slots.py` + `tests/test_portrait_slots.py`; 32 tests pass (with U1) | `a39918c6` |
| U4 | 1 | `u4-batch` | `.claude/worktrees/u4-batch` | `tools/portrait_batch.py` + `tests/test_portrait_batch.py`; 21 tests pass (23 after the audit fixes) | `f9398021` |
| U3 | 2 | `u3-install` | `.claude/worktrees/u3-install` | `headshots/portraits/install.py` + `tests/test_portrait_install.py`; 73 tests pass with slots/pack | `4ee2d1b3` |
| U6 | 2 | `u6-cast` | `.claude/worktrees/u6-cast` | `tools/portrait_cast.py` + `tests/test_portrait_cast.py`; 58 tests pass with store | `631b192c` |
| U5 | 3 | `u5-framing` | `.claude/worktrees/u5-framing` | `headshots/portrait_converter/framing.py` + `converter.py` + `install.py` + `tests/test_portrait_framing.py`; 101 tests pass with converters/install/slots | `ae137679` |
| U7 | — | — | — | not built (conditional on the first real import snapshot; Wave 0 PC owed) | — |
| U8 | — | — | — | not built (PC Wave 4 owed: pack build/check, Mu Test proof, Mu Base with JR go-ahead) | — |
| Audit fixes | — | — | — | audit-cp M-5204 F1–F9 + NITs and M-5131 F1–F4 fixed for `portrait-audit-fix` (deepseek-v4.1-flash, 2026-12-16); 219 portrait tests pass | — |
