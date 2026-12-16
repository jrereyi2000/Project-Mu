# P8-15 Portrait Wave 0: PC Library Dump, Vanilla Framing Measurements, Q5 Comparison

**Run 2026-12-16 by `portrait-wave0-pc` (deepseek-v4.1-flash, `/builder`), HANDOFF M-5235.**
PC-1 short slot using windowless `MmcHarness.exe` only: **no Madden launch, no save/database/pack
writes, EADesktop never touched**. This is the Wave 0 PC evidence for
`docs/in_progress/PORTRAIT_PIPELINE_PLAN.md` §2.3 (library map) and §2.6 (vanilla framing, Q5/R6).

## 1. Harness rebuild and game build

- `tools/mmc_harness/build.sh` is the `/target:winexe` windowless build (f079c12a and later); the
  installed `C:\Madden27Modding\MuHarness\MmcHarness.exe` was **stale** (mtime 05:14, PE subsystem 2
  from an older compile, while `tools/mmc_harness/MmcHarness.cs` was modified 07:05 and commits
  `f079c12a`/`f31b9e0f`/`8d438cb2` followed). Rebuilt with `bash tools/mmc_harness/build.sh` at
  2026-12-16 09:38 EST; PE subsystem remains 2 (GUI/winexe), no window.
- One baseline `tools.mod_builder.harness.run(["info"])` call:

| Field | Value |
|---|---|
| `ok` | `true` |
| `editor_version` | `1.1.0.7` |
| `game_build` | **`3491796`** (expected 3491796+) |
| `cache_build` | `3491796` |
| `ebx_count` | `1,456,892` |
| `ebx_readable` | **`true`** |
| `initfs_files` | `159` |
| `fingerprint` | `6693ede1c207867b2ff7239fddd34f4b2bbfb88c` |
| `profile` | `Madden27` |

## 2. Library map: `docs/reference/player_portrait_library.json`

- Dumped `content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assetlibrary_playerportraits_brt`
  (`ImageLibraryRefTable`) with `ebx-dump`; `root.AssetMetaList` holds **5,365** entries, **5,365
  unique `AssetId`** values spanning `0..14597` (`0` = `plpo_Blank`).
- Matched every `AssetName` to `data/mod_builds/_index/madden27_assets.sqlite` (read-only): all
  **5,365/5,365** names exact-match an `ebx` `ImageLibraryTexture` row under
  `content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/` (4,956 unique paths
  because generic assets such as `plpo_generic_1_001_morphed` are shared by several IDs).
- Sanity check: **`10036` -> `.../assets/plpo_CokerJalen`** ✓.
- **ID 0 (`plpo_Blank`) is omitted from `assets`**, leaving **5,364 positive IDs**: `0` is the
  no-portrait blank placeholder, never allocatable, and `tools.portrait_pack.load_library` (shared
  by `tools.portrait_slots`) requires positive portrait IDs — including `"0"` made the real file
  fail to load. All 5,364 positive BRT entries are kept and exact-matched; no other omission.
- Schema committed: `{"source": "assetlibrary_playerportraits_brt, MmcHarness.exe ebx-dump, game build 3491796",
  "blocked_ids": [...], "assets": {"<id>": "<asset path>"}}` (585,961 B; SHA-256
  `4cb46d89e9e05250ca6b29e990e21ff8f3ba19d0f8182d024e1ba3aec201885e`), sorted by numeric ID.
  `tools.portrait_pack.load_library` reads it cleanly (pinned by `tests/test_player_portrait_library.py`).
- **`blocked_ids` (76 IDs)** = the coach-block collision **5355** (`plpo_McQuaideJake`, the only
  `PlayerPortraits` entry inside `COACH_PORTRAIT_RANGE` 5324–5484) **plus the 75 coach-used IDs
  that exist in the PlayerPortraits library**. Coach IDs came from a **read-only** read of
  `CAREER-MUBASE` through `pipeline/save_reader/pc_save_reader.mjs` (reader_version 12; it reads a
  temp copy with `saveOnChange:false`; the save was never written): 127 live coaches, 118 unique
  `portrait` values, 75 of them also present as PlayerPortraits `AssetId`s (shared numeric space,
  see `MADDEN_COACH_RECORDS.md` §4.2). Values: 1, 3–9, 12, 14, 15, 18–20, 23–27, 29, 31, 33–36, 38,
  44–47, 48–52, 323, 325, 327, 365, 370–372, 375, 377, 380, 382, 383, 385, 391–393, 395, 397, 399,
  400, 404, 510, 513, 514, 516, 520, 524, 526, 528, 531–533, 544, 551, 557, 558, 560, 563, 565, 569,
  plus 5355. The allocator still enforces live players/coaches and the coach block from the snapshot
  it is given; this file's list is the static collision baseline.

## 3. Vanilla portrait exports and 512² bbox measurements

Exported with `MmcHarness.exe export-texture <asset> <out.png>` (texture reported `512x512`,
`BC7_UNORM`, `mips=1`, `flags=1`) into the git-ignored work dir
`data/portraits/review/vanilla_exports/`:

| AssetId | Asset | Role | PNG | Box at alpha > 0 (x0..x1, y0..y1) | w×h | Headroom y0 / 512 | Side gaps L/R | Bottom gap | Headroom at alpha > 128 |
|---:|---|---|---|---|---|---|---|---|---|
| 10036 | `plpo_CokerJalen` | active player | `plpo_CokerJalen.png` | 20..491, 92..511 | 472×420 | **92 px = 18.0 %** | 20 / 20 | 0 | 98 px = 19.1 % |
| 704 | `plpo_HurtsJalen` | active player | `plpo_HurtsJalen.png` | 44..479, 136..511 | 436×376 | **136 px = 26.6 %** | 44 / 32 | 0 | 143 px = 27.9 % |
| 14446 | `plpo_legends_BradyTom` | retired/legend | `plpo_legends_BradyTom.png` | 8..511, 104..511 | 504×408 | **104 px = 20.3 %** | 8 / 0 | 0 | 108 px = 21.1 % |
| 3981 | `plpo_generic_1_001_morphed` | shared generic | `plpo_generic_1_001_morphed.png` | 5..507, 120..511 | 503×392 | **120 px = 23.4 %** | 5 / 4 | 0 | 126 px = 24.6 % |
| 5355 | `plpo_McQuaideJake` | coach-block collision (blocked) | `plpo_McQuaideJake.png` | 0..511, 108..511 | 512×404 | **108 px = 21.1 %** | 0 / 0 | 0 | 114 px = 22.3 % |

"Head bbox" here is the **opaque-subject alpha bounding box** on the 512×512 canvas (no separate
face/head detector was run; the bbox top is the crown of the hair/head). Every portrait is anchored
to the bottom edge (`y1 = 511`, bottom gap 0); the framing difference is the top headroom and the
subject scale. `alpha > 0` is the export's raw transparency; `alpha > 128` is shown as a
higher-confidence opaque-core reading.

**Summary of the 5 vanilla exports (headroom):**

| Threshold | Values | Min | Median | Mean | Max |
|---|---|---|---|---|---|
| alpha > 0 | 92, 104, 108, 120, 136 px | 92 (18.0 %) | **108 (21.1 %)** | 112 (21.9 %) | 136 (26.6 %) |
| alpha > 128 | 98, 108, 114, 126, 143 px | 98 (19.1 %) | **114 (22.3 %)** | 117.8 (23.0 %) | 143 (27.9 %) |

The 2026-12-07 spike's `y=88..512` (~17 % headroom) for `plpo_CokerJalen` is consistent with this
export's `y=92..511` at `alpha > 0` (98 at `alpha > 128`).

### Smaller legacy converter framing (same player, Q5 comparison)

Current converter default (`headshots/portrait_converter/converter.py::frame_headshot`, legacy 5 %
headroom / 0 % bottom / 3 % side margins, contain fit) on `static/players/1325.webp` (700×508,
opaque bbox `(9, 0, 677, 508)`):

| Framing | Bbox at alpha > 0 (x0..x1, y0..y1) | w×h | Headroom | Side gaps L/R |
|---|---|---|---|---:|---|
| Vanilla export `plpo_CokerJalen` | 20..491, 92..511 | 472×420 | **92 px = 18.0 %** | 20 / 20 |
| Legacy converter (5 %/3 %, contain) | 16..493, 146..511 | 478×366 | **146 px = 28.5 %** | 16 / 18 |

Legacy sits **54 px lower** (8.5 % more headroom) and its subject is 54 px shorter vertically
(366 vs 420) because the wide 700×508 cutout is width-limited and contain-fitted. This is the
"smaller/lower" framing the spike noticed.

### JR Q5 contact sheet (both framings side by side)

- Windows path: **`C:\Users\jrere\Documents\MuPortraits\framing_vanilla_vs_smaller.png`**
- Repo copy: **`data/portraits/review/framing_vanilla_vs_smaller.png`** (git-ignored under `data/*`,
  244,794 B, SHA-256 `2192e2de1cd2a1f723c565977283904bece3d476a6c8c3fccb6680ad5b308a27`)
- Left panel = vanilla game export `plpo_CokerJalen` (bbox/headroom labels); right panel =
  legacy converter cutout from `static/players/1325.webp`; both on a checkerboard with the bbox-top
  guide line and bbox/headroom/side-gap numbers. The two panels use different source faces (vanilla
  export vs Mu's current cutout); compare framing geometry only.
- **Q5 remains JR's choice.** `framing.py` was **not** modified: `legacy` stays the install default,
  `madden_portrait` stays provisional/refused while `measured=False`. The measured median headroom
  is 21.1 % (`alpha > 0`) / 22.3 % (`alpha > 128`) across 5 exports, not the provisional 17 %; if
  JR chooses vanilla framing, update `_PROVISIONAL_MADDEN_*`, the sub-headroom/scale basis and
  `measured=True` from this measurement in the followed-up unit.

## 4. First real draft-class import snapshot (Wave 0 step 3)

**Pending / not yet available.** Read-only check on 2026-12-16: `data/draft/classes/` holds
`CAREERDRAFT-CFB2027`, `CAREERDRAFT-CFB2028`, `CAREERDRAFT-CFB2029` whose manifests all carry
`"prospects": null` (pre-import); `/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/` holds only the
three class files with no imported save snapshot; the available tuning snapshots
(`data/tuning/seasons/*/snapshot*.json`) are tuning runs, and their `draft_class` entries carry
only `pgid`, `draft_position`, `initial_draft_rank`, `true_overall_ranking`, `visible` — no
portrait field and no import verify receipt. R5/Q3 and the conditional U7 remain undecided until
the first real import is run and a snapshot read.

## 5. What was not done

No Madden launch; no save, database or pack/fbmod writes; no portrait pack generated, built or
installed; no `.fbmod`; no change to `headshots/portrait_converter/framing.py` or the install
default; EADesktop not touched. Exports and the contact sheet are git-ignored review artifacts;
the committed files are this note, `docs/reference/player_portrait_library.json` and the small
offline library-reference test.
