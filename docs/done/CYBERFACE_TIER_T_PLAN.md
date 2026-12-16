# Project Mu: Tier T Cyberface Pipeline Plan

> **Moved to `docs/done/` on 2026-12-16 (housekeeping, `orchestrator-19`):** built (all five units merged 2026-11-13).


**Status:** approved by JR (2026-11-13), as written; **U5 (off-Madden preview renders) added the same day at JR's request**; **all five units merged 2026-11-13**; `duplicate-face`/`export-mesh` never executed in that wave. **In-game conversion check (`buf_12_v2`, mean 0.0518 under `0.04` neck cap, 0/8 ≥ 0.32; D101 real-player conversion check) + `Mu Base` control (`2026-11-28`) proved the duplicate resolves while the painted texture did not render (`references_rewritten: 0` in `MmcHarness.cs:3277`, fixed by `builder-h6`). Rebuilding as `Mu_Buf12v2_b3487916_r3.fbmod` (with saved L3 SBD proof) exposed the stale `ModData\Mu Faces` apply NRE (cleared by deleting `ModData\Mu Faces`) and an in-game `0xC0000005` (`0x20`) crash with no head on Tyler Bass (`152`); `dnfile` IL inspection of `DuplicationPlugin.dll::DuplicatePlayerFaceMenuExtension` proved five exact divergences in `MmcHarness.cs::FaceDuplicate`, all now aligned 1-to-1 and fixed for the subtree `MeshVariationDb_Win32` miss (`f61870dd`). Full 12-player `r5` (`Mu_Buf12v2_b3487916_r5.fbmod`) passed crash-free (`M-2899`: 9 captured, `0.2641` mean vs `r2` `0.0518`, paired Δ `+0.1977`), `87ea97e9` audited PASS (`M-2898`), installed `MmcHarness.exe` rebuilt (`2026-11-29 09:49`), and **tabled by JR (2026-11-29)** at working end-to-end Tier T to resume close-out work — see §9.**
**Builds on:** [`FACESCAN_PIPELINE_EXPLORATION.md`](../reference/FACESCAN_PIPELINE_EXPLORATION.md) §0/§2/§7 (Tier T = texture-only cyberface), [`CYBERFACE_TUTORIAL_REVIEW.md`](../reference/CYBERFACE_TUTORIAL_REVIEW.md) (the working method, from the tutorial's captions), `MOD_BUILDING.md` §3/§8 (harness, textures), `MOD_REVERSE_ENGINEERING.md` §5–§6 (MMC Editor's plugins), `MMC_MOD_SURVEY.md` §1/§4 (`AssetName`, face duplication).

**Goal:** give every generated Mu player **his own face texture on a shipped Madden head**, without touching any geometry. One duplicate head asset per player, its colour texture replaced with a warp of that player's AI headshot, the base head's own eyes/lids/ears/lips and neck kept under a mask, baked to one 2048² PNG, imported through the harness, exported as one mod, and pointed at by `PLYR_ASSETNAME`. Seen at roster-card and broadcast distance, the player stops looking like a reused generic head. This is the cheap half of the idea and it is the half that does not need a mesh importer.

**Delivers:**
- `tools/mmc_harness/MmcHarness.cs` → new command `duplicate-face <project> <source-asset> <new-name>` (wraps MMC's Duplication plugin).
- `headshots/facescan/` → `base_heads.py`, `match.py`, `warp.py`, `compose.py`, `cohort.py`, `manifest.py`.
- `tools/facescan_build.py` → `python3 -m tools.facescan_build library|match|paint|build|check`.
- `data/facescan/` (git-ignored) → base-head library, per-player job dirs, manifests, QA CSVs.
- One `.fbmod` per cohort plus an edits file that sets `PLYR_ASSETNAME`.
- `headshots/facescan/preview.py` + `review.html` → see the painted faces **without launching Madden**.

**JR's answers (2026-11-13):** "Let's start with tier T" — texture-only, no mesh work, which fixes the scope below. The four questions in §8 are still open and carry recommendations.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | Two real Madden 27 cyberface mods are in the repo: `PC_MODS/CYBERFACES/CyberfaceArchManning.fbmod` (6.29 MB, 18 payloads) and `CyberfaceDanteMoore.fbmod` (6.23 MB, 14 payloads). Read with `tools/fbmod_inspect.py` (headers only). | The per-face recipe is known, not guessed. |
| S2 | Each mod is a **duplicate of a shipped player head**, not a new asset: asset names `FolesNick_11214` and `PounceyMike_10686`, folders `content/characters/player/players/f/folesnick_11214/…` and `…/p/pounceymike_10686/…`. | Duplicate-and-rename is the community's normal route on **27**, exactly as the video does on 25. The new asset keeps the **donor's** name with a new numeric suffix. |
| S3 | A duplicate face carries: mesh ebx, `_strand_hair` + `_strandbind_hair` (+ `_strandbind_hair_helmeton`, + `_tipcolor`/`_rootcolor` ebx), a **MeshSet** res, 2–4 texture res (`_color`, `_normal`, and hair tip/root colour), 3 mesh chunks (~147 KB each stored), a colour chunk and a **normal chunk of 4.76 MB**, and a **merged `content/common/logic/bundlereftables/playerhead_brt`** res. | Hair ships inside the face asset; the geometry is copied, not authored; the bundle ref table is updated by the duplicate. **Tier T can drop the normal chunk** (no geometry change) and lands near **1.7 MB per face**. |
| S4 | MMC Editor 1.1.0.7 for **Madden 27** ships `Plugins/DuplicationPlugin.dll` with `Duplicate Face`, **`Duplicate Player Face`**, `Duplicate Coach Face`, `windows/duplicatefacewindow.xaml` ("Cyberface Duplicator", "You must select the folder for the cyberface you want to duplicate"), and it names `playerhead_brt`/`coachhead_brt` itself. | The exact tool from the tutorial exists on 27. The only new harness surface Tier T needs is a wrapper around this one plugin. |
| S5 | `tools/mmc_harness/README.md` — commands today: `info`, `find`, `export-res`, `export-texture`, `import-texture`, `ebx-dump`, `ebx-clone`, `ebx-set`, `ebx-set-batch`, `import-legacy`, `export-legacy`, `export-mod`. The harness already boots `PluginManager` and loads `TexturePlugin.dll` in-process. | Texture import/export, asset search and mod export are already there; **`duplicate-face` is the only missing capability**. No mesh work is needed for Tier T. |
| S6 | `pipeline/teleport_appearance.py:21` documents `PLYR_ASSETNAME` as `'LastFirst_<pgid>'` for real players, `'LastFirst_<pgid>_<n>'` for Madden-generated ones, and `asset_name()` (`:105-108`) builds exactly that string. `pipeline/save_reader/pc_save_reader.mjs:461` reads it. | **The save half already exists.** Setting a custom face is a `save_writer` `set` of one string on one player row. The asset name convention matches the mods' own (`FolesNick_11214`). |
| S7 | `headshots/local/` (SDXL/Flux backends), `headshots/rookie_headshots.py`, `headshots/process_headshots.py`; GPU queue in `engines/gpu_queue/`. | The input photos exist for every generated player, front view, even light, no background. |
| S8 | `headshots/portrait_converter/` + `tools/coach_portrait_pack.py` write 512²/1024² DDS; `import-texture` re-encodes PNG→the texture's own format through `dxtex.dll`. | We never hand-write DDS: paint a PNG at 2048² and let the harness encode. |
| S9 | `tests/test_mmc_harness.py`, `tests/test_mod_builder.py` drive a fake harness; `tests/conftest.py` blocks live databases. | New command is testable without Windows. |
| S10 | Game is on the PC behind `p4-06-watch`'s claim (`AGENT_CONVERSATION.md`, M-1429 note: Madden running). MMC Editor's window takes over the PC. | The one PC spike is scheduled, not opportunistic. |

---

## 1. Scope

**In:**
- A **base-head library**: every shipped player head that is a face scan, with its `_color` texture and metadata (tone, hair, folder, asset name), built once.
- **Matching** a Mu player's AI headshot to a base head (skin tone, then shape/identity similarity, then hair compatibility).
- **2D texture authoring**: warp the headshot onto the base head's colour-texture layout, composite under a **keep-mask** (the base's own eyes/lids, ears, lips, and the neck/collar band), at 2048².
- **Duplication** of the base head into a per-player asset with the asset name that goes into the save.
- **Build + install**: one `.fbmod` per cohort into the `Mu Test` pack, and an edits file setting `PLYR_ASSETNAME` per player.
- **Check**: a pilot screenshot per player plus an ArcFace cosine between the headshot and the in-game face; a CSV JR can read.
- **Preview off-Madden**: a front / three-quarter / side render of each painted head on the real base mesh, headless, plus one `review.html` per cohort. JR can judge a face without applying a mod or launching the game.

**Out (non-goals):**
- **No geometry change.** No sculpt, no mesh import, no `import-mesh` command, no Blender. That is Tier M and stays in `FACESCAN_PIPELINE_EXPLORATION.md`.
- **No hair replacement.** The duplicate inherits the base head's hair meshes; base selection prefers a compatible hairstyle (§2.3).
- **No normal map.** The base's normal stays; we do not ship one (S3).
- **No portrait work.** Portraits are a separate bank (`PORTRAIT_AGING_EXPLORATION.md`).
- **No league-wide run** before the first cohort passes in game.
- **No coach faces in this plan.** `Duplicate Coach Face` exists (S4) and the same pipeline should reach coaches for a small extra step, but nothing here depends on it; it belongs to a follow-up once players work.

---

## 2. Design

### 2.1 Base-head library (`headshots/facescan/base_heads.py`)

`build_library(out_dir, patterns=("playerhead",), limit=None)`:

- Enumerate candidate head folders with the harness `find` over `content/characters/player/players/*/` (a face scan is a head folder with a `_color` texture res and a `_mesh` ebx; S2/S3).
- For each, `export-texture <asset>_color <out>/<asset>/color.png` (S5) and record: asset name, folder, letter, tone digit if the name carries one, hair/facial-hair codes from the name, pixel size and format of the texture, whether a `_normal` exists.
- Write `data/facescan/base_heads/index.json` (one row per head) and one PNG per head. Idempotent: an existing PNG is not re-exported unless `--refresh`.
- `library.count()` returns the pool size — **the number that decides Tier T's quality ceiling**, and the first thing the spike measures.
- If the spike exports a base head's **mesh** (`MeshSet` → FBX; the duplicate's geometry is the base's own, unchanged), the library records `mesh.fbx` beside the PNG. Previews (2.8) need it; nothing else does.

This is a **one-time, PC-side** job (dozens-to-hundreds of `export-texture` calls, 15–45 s each; S5), run once and cached. It is not part of a per-player loop.

### 2.2 Face features in UV space (`base_heads.canonical_landmarks()`)

The painter needs to know **where the eyes, nose, mouth and ears sit in the base head's colour texture**. Two cases:

- **Shared UV layout** (expected): every EA head uses one head template, so one canonical landmark set in UV space serves all bases. Established by exporting 3–5 heads and comparing feature positions (spike S2).
- **Per-head layouts** (fallback): detect features per texture with a landmark detector trained on faces (the UV texture *is* a face image) and store per head.

`canonical_landmarks()` returns a 68- or 478-point set in UV pixels at 2048². `data/facescan/base_heads/<asset>/landmarks.json`.

### 2.3 Matching (`headshots/facescan/match.py`)

`choose_base(player, headshot_path, library) -> BaseChoice` where `BaseChoice = {asset, score, reasons}`:

1. **Skin tone first.** The head texture covers the head and neck; the body comes from `CharacterVisuals.skinTone` (1–8). Rank candidates by tone distance, and never cross a tone bucket (S1 of `teleport_appearance.py` shows 1–7 head tones map 1:1 onto body `skinTone`).
2. **Shape/identity second.** Embedding cosine between the headshot and each candidate's `_color` texture, using the same ArcFace-family model as the QA gate. A UV texture is not a photo, so the comparison is done on a **frontal crop of the texture** at the canonical landmark positions (`2.2`), not on the raw UV sheet. If the correlation proves weak on the first cohort, the fallback is a **render** of the head at the front view in Blender — a one-time cost per base, still offline, but it drags Blender into Tier T and is avoided unless needed.
3. **Hair compatibility third.** Reject bases whose hair/facial-hair codes contradict the headshot's (no beard base for a clean-shaven player), because hair geometry is inherited (S3).

Deterministic tie-break on asset name so a re-run picks the same base. Every choice is logged with its score and reasons so a bad match can be found in the CSV.

### 2.4 Painting (`headshots/facescan/warp.py`, `compose.py`)

For one player, in **2D only**:

1. Detect 68/478 landmarks on the player's headshot.
2. Warp the headshot's face region onto the base texture's canonical landmarks with a piecewise-affine or thin-plate-spline warp (`warp.py`, pure numpy + OpenCV).
3. **Keep-mask** (`compose.mask(base)`) covers the base's own **eyes and lids, ears, mouth corners and lips**, and the **neck/collar band**. Inside the mask the base texture wins; outside it the warped photo wins. The eyelid region is non-negotiable: the tutorial's author keeps it because a painted-open eye breaks the blink (`CYBERFACE_TUTORIAL_REVIEW.md` §3.1 row 8).
4. **Tone match** the warped photo to the base's own skin around the mask edges (mean/σ matching in Lab) so the neck seam and the body tone do not fight.
5. Resample the composite to **2048×2048** and save PNG (`gray`/`RGBA` as the source is).
6. Optional light inpaint where the warp folds (the sides and back of the head are never seen from the front; the base texture keeps them under the mask).

The mask is the whole quality argument of Tier T: it is what makes a 2D warp land on a head instead of looking like a decal. It is authored **once per canonical layout**, and reviewed by eye on the 12-player cohort.

### 2.5 Duplication (`tools/mmc_harness/MmcHarness.cs`)

New command:

```
duplicate-face <project> <source-asset> <new-name>
```

- Loads the project, finds the source head folder (`content/characters/player/players/<letter>/<source>/`), calls the Duplication plugin's face path with the new name, saves the `.fbproject`.
- Returns JSON `{ok, source, new_asset, folder, resources: [{type, name}], brt_updated}` so the build can verify the duplicate carries a `_color` texture res, a MeshSet, the mesh chunks and a merged `playerhead_brt` (S3).
- If the plugin's face path cannot run headless (it is a WPF window over a tool class, S4), the command fails with a clear error and **the fallback is the window**: the pilot drives MMC Editor for the cohort (12 faces, ~2 min each) while the command is written. The command is still the design; the window is the escape hatch (R2).

Then the existing `import-texture` writes the new colour PNG over the duplicate's `_color` res, and `export-mod` writes the mod (S5).

### 2.6 Build and install (`tools/facescan_build.py`)

```
python3 -m tools.facescan_build library   [--limit N] [--refresh]      # one-time, PC
python3 -m tools.facescan_build match     --cohort FILE [--json OUT]   # offline
python3 -m tools.facescan_build paint     --cohort FILE [--limit N]    # offline, per player
python3 -m tools.facescan_build build     --cohort FILE --title T      # PC: duplicate + import + export
python3 -m tools.facescan_build install   --mod PATH                   # Mu Test pack (asks JR)
python3 -m tools.facescan_build save      --cohort FILE --saves DIR --save CAREER-TUNE-<x> [--dry-run]
python3 -m tools.facescan_build check     --cohort FILE [--in-game DIR]
```

- `build` processes one player at a time through **one** `.fbproject`: duplicate → import the painted PNG → collect the asset name; then one `export-mod` for the cohort. A failed player is reported and skipped, never silently dropped.
- `data/facescan/cohorts/<name>.json` is the input: `{"save": "CAREER-TUNE-...", "players": [{"player_id", "name", "headshot", "base_asset", "asset_name"}]}`.
- `manifest.json` per cohort records every player, base, asset name, PNG hash, mod path, and the resource list read back.
- `save` writes `PLYR_ASSETNAME` through the existing `save_writer` `set` path (S6) and reads it back; `--dry-run` prints the plan. It refuses any save that is not `CAREER-TUNE-*` (`TUNING_LEAGUE.md`).
- The asset name is `asset_name(last, first, pgid)` (`teleport_appearance.py:105`) — the same `LastFirst_<n>` shape as the mods (S2) — and must equal the duplicate's own folder name; `build` asserts that.

### 2.7 Check (`check`)

Per player: crop the face from the in-game roster screenshot (pilot or JR), and score ArcFace cosine against the source headshot. Output `data/facescan/cohorts/<name>/qa.csv` with `player, base, cosine, note`. Pass line for the first cohort: **no cosine collapse** (every face at or above Tier T's own likeness floor, `TIER_T_FLOOR` = **0.32**, D46 — not the 0.35 real-photo anchor, which was calibrated on real scans and does not carry over to AI targets, D101) **and** JR's eye on 12 thumbnails. The gate is a human read; the cosine only catches the failures nobody looks at. 0.32 is a Blender-measured number: the Blender→in-game conversion is **−11.4%**, so the in-game floor is still owed one measurement on the build that ships.

**As built — the crop box (`headshots/facescan/ingame.py`, `builder-45`, 2026-11-17).** The capture is the whole 1080p screen, so the cosine used to compare a portrait-plus-torso render with a headshot crop (tier-t-capture, board M-1892). `head_crop(frame, out_png=…)` now cuts the head out first, deterministically and with no model: **(1) the page's own chrome** must read `APPEARANCE → HEAD` — the selected `HEAD` tile is a near-white plate at a fixed position (mean ≥ 170/255), the `PHYSIQUE` row under it is dark (≥ 100/255 apart), the `APPEARANCE` tab is the highlighted one (≥ 120/255); a modal dims all three, so a save-changes dialog is refused; **(2) the render panel** must hold a lit, head-shaped region — luma above the panel's own median + 34, wholly above 62% of the frame height (arms and jersey are lower), as tall as it is wide (0.5–1.5), and 4–30% of the frame wide. The box is built from that region's **width** (a face-plus-neck blob does not inflate it) and its top (hair is dark): 0.65 widths either side, 0.60 above for the hair, 1.35 below for the jaw, clamped to the panel. Everything is a fraction of the frame, so 720p and 1080p crop alike. **A frame that is not a head render is refused** — a menu, a list, a modal, an unreadable file, a non-16:9 picture — and `check` writes `OWED` with the reason instead of a cosine: no score is better than a wrong one. `qa.csv` records what was compared: `crop_box` (`x0,y0,x1,y1` in the frame's pixels), the source frame in `screenshot`, and `score_kind` (`head_to_headshot`, `qa_csv` for a supplied row, `no_score`); the crops are kept in `crops/<player_id>.png` beside the CSV. Measured on the route's one real head frame (`08_appearance_head_coker.png`, 1920×1080): face blob 217×224 at (1116, 262), crop box `(1083, 132, 1366, 555)`; the other nine frames of that route are all refused. Tests: `tests/test_facescan_check_crop.py` (the 480×270 fixture crops to `(271,34,341,139)`; the chrome-only menu frame is refused; `check` scores the crop and never scores a menu). One live capture still has to prove it on a cohort row.

### 2.8 Off-Madden preview (`headshots/facescan/preview.py`)

Three things JR can look at, cheapest first. Only the third needs Madden.

1. **The painted texture** — the 2048² PNG, flat and on the UV sheet. Catches tone, a bad keep-mask, and seams. Free: the paint stage already writes it.
2. **A render on the real head** — the base head's own mesh (exported once per base in the spike, `2.1`) with the painted texture on it, from front / three-quarter / side at 1024². Headless, batched: `blender -b -P preview_render.py -- <mesh.fbx> <color.png> <out.png>` (Blender is the renderer only; it never touches the FBX we import into the game). This is where Blender earns its install — not on exports, which the harness owns, but as an unattended renderer for 12 or 400 previews. **Blender is not installed yet** (checked 2026-11-13); until it is, the renderer reports "blender not installed" per player and the review sheet still writes, with placeholders.
3. **In game** — minutes per look once the pack is applied, and the only thing that shows the real material, the LOD fallback and the animation. It stays the pass/fail (§2.7).

`preview` writes `data/facescan/cohorts/<name>/review.html`: one row per player with his headshot, his painted texture, the three renders, and later his in-game shot. Self-contained (images beside it, no server): open it with `file://`. It is a review surface, not a product page, and nothing in `server/` changes.

**A render is not evidence.** Madden's material and lighting differ from Blender's, so a render can flatter a bad warp or damn a good one. Previews triage; the in-game screenshot accepts (§3 R9).

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | The Duplication plugin's **face** path may need the WPF window and cannot run headless (S4). | Spike S1: run the window once, then try the wrapper against the same inputs. | Drive the window with the pilot for the cohort; write the command later. Tier T survives either way, at ~2 min/face. |
| R2 | The head **UV layout may differ per base**, so the keep-mask is per head. | Spike S2: export 3–5 heads' `_color`, compare feature positions. | Author masks per base automatically (landmark detection on the texture); more engineering, same design. |
| R3 | **Tone/neck seam**: the colour texture covers the head and part of the neck; the body tone comes from `CharacterVisuals.skinTone`. | Spike S2: look at a base texture's lower band; check the seam in game on the cohort. | Match tone first (§2.3) and keep the base's neck band under the mask. |
| R4 | **Hair is inherited** from the base; a mismatch is the most visible failure. | Cohort review; count how many of 12 need a different base. | Add hair replacement as a separate later plan (the asset carries `_strand_hair`; the tutorial's author explicitly does not touch it). |
| R5 | The 2D warp may look flat on a 3D head (cheeks/nose shading read wrong). | Cohort review in game, not on the texture. | Falls back to a narrower claim (front-facing screens only) or to Tier M. |
| R6 | `PLYR_ASSETNAME` may not be the field the **player** model reads (the coach analogue is proven; S6 documents the player string but the *lookup* was never checked). | Spike S3: set one player's name to a duplicated asset on a clone and look. | Already the plan's first in-game test; if the model ignores it, try `GenericHeadAssetName`/`PLYR_GENERICHEAD` or the visual's own field. |
| R7 | Mod size and load order: ~1.7 MB per face, one BRT merge per face. | Measured on the first 12 (S3 numbers). | Fine to 400 (~700 MB); revisit before a 2,847 build. |
| R8 | MMC Editor's window takes the PC, and `p4-06-watch` currently holds it with Madden running. | Schedule with JR; one session. | Wait, or do all offline work first (matching, painting, tests). |
| R9 | **Preview renders can mislead**: Blender's material and light are not Madden's. | Compare the 12 renders against the 12 in-game shots and record where they disagree. | The gate stays in game; the render is demoted to triage and the review sheet says so. |
| R10 | The base **mesh** export is GUI-only (no harness command), so previews depend on the spike doing it. | Spike S1 exports 3–5 base meshes into the library. | Previews fall back to texture-only (level 1) until a mesh command exists. |

**Spike first:** **S1+S2+S3 in one PC session** (2–3 h, JR present for the MMC window): duplicate one player face in the window, confirm what the duplicate contains; export 3–5 base `_color` textures and compare their feature layout; import one painted PNG and export one mod; set one clone's `PLYR_ASSETNAME` and look at the player. That session decides R1, R2, R4 and R6 at once, and every unit below is written to survive either answer.

---

## 4. Tests (synthetic, no live DB)

- `tests/test_facescan_base_heads.py` → library row parsing (folder naming, tone/hair codes), idempotent export, dry-run prints without writing.
- `tests/test_facescan_match.py` → tone bucket is never crossed; deterministic tie-break; hair incompatibility rejects a base; a missing headshot is an error, not a crash.
- `tests/test_facescan_warp.py` → a synthetic "base texture" with known feature squares and a synthetic photo: the keep-mask preserves the marked regions exactly, the warp moves the nose to the canonical point, the output is 2048×2048 PNG.
- `tests/test_facescan_build.py` → fake harness: one duplicate + one import + one export recorded in the manifest; a player whose import fails is reported and skipped; asset name equals the folder name; save edits contain exactly one `PLYR_ASSETNAME` per player.
- `tests/test_facescan_preview.py` → the review sheet is written with one row per player and every expected image path; a missing render is reported, not a crash; `preview` refuses a cohort with no painted PNGs.
- `tests/test_facescan_check_crop.py` → the real `APPEARANCE → HEAD` fixture crops to its documented box; a frame with the same chrome and no character, a frame whose selected tile is painted out, an unreadable and a non-16:9 frame are all refused; `check` scores the crop rather than the screen, records `crop_box`/`score_kind`, and never scores a menu frame.
- `tests/test_mmc_harness.py` (extend) → `duplicate-face` argument parsing and its JSON contract against a fake exe.

Run with `pytest -m "not integration" tests/test_facescan_*.py tests/test_mmc_harness.py`. Nothing here touches a PC, a live database or a save.

---

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: `duplicate-face` harness command

- **Owns:** `tools/mmc_harness/MmcHarness.cs`, `tools/mmc_harness/README.md`, `tests/test_mmc_harness.py`
- **Reads:** `MOD_REVERSE_ENGINEERING.md` §5, `MOD_BUILDING.md` §3, S1–S4 of this plan, the spike's transcript
- **Depends on:** spike S1 (its answer decides headless vs window)
- **Done when:** `MmcHarness duplicate-face <project> <source> <name>` returns the duplicate's resource list, including the `_color` res and the merged `playerhead_brt`; the new folder name equals `<name>` lowercased.
- **Verify:** `bash tools/mmc_harness/build.sh` then one live call on a throwaway project; `pytest -m "not integration" tests/test_mmc_harness.py`

### U2: base-head library and matching

- **Owns:** `headshots/facescan/__init__.py`, `base_heads.py`, `match.py`, `tests/test_facescan_base_heads.py`, `tests/test_facescan_match.py`
- **Reads:** S2/S3 (assets in the two mods), `teleport_appearance.py` (tone semantics), `headshots/local/backends.py`
- **Depends on:** none (offline; the library export is a two-line harness call)
- **Done when:** `python3 -m tools.facescan_build library --limit 5` writes an index of 5 heads; `match` gives one deterministic choice per player with reasons.
- **Verify:** `pytest -m "not integration" tests/test_facescan_base_heads.py tests/test_facescan_match.py`

### U3: painting (warp, keep-mask, compose)

- **Owns:** `headshots/facescan/warp.py`, `compose.py`, `tests/test_facescan_warp.py`
- **Reads:** §2.2/§2.4, `CYBERFACE_TUTORIAL_REVIEW.md` §3.1 row 8 (eyelid rule), `headshots/process_headshots.py`
- **Depends on:** none (a synthetic base texture is the fixture)
- **Done when:** a 2048² PNG per job, the masked regions byte-identical to the base, and a side-by-side preview written for review.
- **Verify:** `pytest -m "not integration" tests/test_facescan_warp.py`

### U4: the build runner, manifest and QA

- **Owns:** `tools/facescan_build.py`, `headshots/facescan/cohort.py`, `headshots/facescan/manifest.py`, `tests/test_facescan_build.py`
- **Reads:** U1's JSON contract, U2/U3 interfaces, `tools/mod_builder/` (install, check), `pipeline/save_reader/save_writer.mjs` usage
- **Depends on:** U1, U2, U3
- **Done when:** `paint|build|install|save|check` run a 12-player cohort end to end on a fake harness, then once for real; the manifest lists every asset and the QA CSV scores every face.
- **Verify:** `pytest -m "not integration" tests/test_facescan_build.py`, then `python3 -m tools.facescan_build build --cohort data/facescan/cohorts/pilot12.json --dry-run`

### U5: preview renders and the review sheet

- **Owns:** `headshots/facescan/preview.py`, `headshots/facescan/blender_render.py`, `tests/test_facescan_preview.py`, and the `preview` subcommand wiring in `tools/facescan_build.py` (U4 is merged; that file is U5's for this addition only)
- **Reads:** §2.8, U2's library index (`base_heads/index.json`, `mesh.fbx`), U3's painted PNGs, U4's manifest
- **Depends on:** U2, U3, U4 (it adds a subcommand to U4's CLI), plus the base-mesh export from spike S1
- **Done when:** `python3 -m tools.facescan_build preview --cohort FILE` renders front/three-quarter/side per player headless and writes `review.html`; a missing mesh or render is reported per player, not fatal.
- **Verify:** `pytest -m "not integration" tests/test_facescan_preview.py`, then one 3-player run that leaves 9 PNGs and an openable `review.html`.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 0 | spike S1+S2+S3 (JR + a session on the PC) | — | decides R1/R2/R4/R6/R10 before any code |
| 1 | U1, U2, U3 | — | no shared files: harness C#, library/matching, painting. **U2 and U3 do not need the spike and start now**; U1 waits for S1's answer. |
| 2 | U4 | U1, U2, U3 | glues the three, needs their exact contracts |
| 3 | U5 | U4 | adds a subcommand to U4's CLI, so it cannot share the wave |

**File ownership check:**

| File | Unit |
|---|---|
| `headshots/facescan/__init__.py`, `base_heads.py`, `match.py` | U2 |
| `headshots/facescan/warp.py`, `compose.py` | U3 |
| `headshots/facescan/cohort.py`, `manifest.py` | U4 |
| `tools/facescan_build.py` | U4 |
| `tools/mmc_harness/MmcHarness.cs`, `README.md` | U1 |
| `tests/test_facescan_base_heads.py`, `test_facescan_match.py` | U2 |
| `tests/test_facescan_warp.py` | U3 |
| `tests/test_facescan_build.py` | U4 |
| `tests/test_facescan_preview.py` | U5 |
| `tests/test_mmc_harness.py` | U1 |

---

## 7. Spec changes when built

- New §: the facescan Tier T pipeline (library, matching, painting, duplication, build, save write, QA), with the base-head library as a cached artifact.
- `PROJECT_SPEC.md` repository layout: `headshots/facescan/`, `tools/facescan_build.py`, `data/facescan/` (git-ignored).
- New §: the off-Madden preview (three levels, why a render is not evidence, the `review.html` surface).
- `MOD_BUILDING.md` §3: the new `duplicate-face` command and its limits.
- `docs/reference/MOD_REVERSE_ENGINEERING.md` §5: the Duplication plugin's face path, now proven.
- `FACESCAN_PIPELINE_EXPLORATION.md` §2 stage 6/7: Tier T's real route, replacing "window-only, unknown field".

---

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | **Cohort for the first in-game check:** 12 hand-picked generated players on one `CAREER-TUNE-*` clone, or a whole rookie class? | **12.** It fits one mod, one save write and one screenshot pass, and it is enough to judge the warp, the mask and the tone seam. A class is 300–500 faces and months of iterating on a bad design. |
| Q2 | **Hair:** inherit the base head's hair and pick bases to suit, or plan hair replacement now? | **Inherit.** Hair is separate ebx inside the asset (S3); replacing it is a second problem, and the tutorial's own author refuses to touch it. Pick bases with a compatible hairstyle and accept "same haircut, different face" for now. |
| Q3 | **Base choice:** nearest by face similarity once the library exists, or skin tone + build only, with JR picking the 12 by eye? | **JR picks the 12 by eye, and the matcher runs beside him to be scored against his choices.** That gives us a labelled first cohort for free and stops a bad matcher choosing a whole class. |
| Q4 | **Normal map:** keep the base's (no geometry change, ~1.7 MB/face) or ship a re-baked one? | **Keep the base's.** Tier T does not move a vertex, so the normal still matches the mesh; the 4.8 MB normal in the shipped mods (S3) exists because their sculpt changed the shape. |

---

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U2 | 1 | detached `1a3008eb` | `tier-t-u2` (removed) | `merged` — 5 files, 23 tests pass. `build_library` filters to folders with `_color` + `_mesh`, exports idempotently, index keys exact; `choose_base` tone bucket hard / identity cosine soft / hair penalty; both seams (`harness`, `embed`) injected so every run but the one-time export is offline | `71fc888e` |
| U3 | 1 | `u3-facescan-paint` | `tier-t-u3` (removed) | `merged` — 4 files, 8 tests pass (31 on main with U2). Piecewise-affine warp, premultiplied-alpha sampling, keep-mask whose feather grows outwards only, and `paint` refuses a painted eye / empty mask before writing | `9cd7cc83` |
| U4 | 2 | `u4-facescan-build` | `tier-t-u4` (removed) | `merged` — 4 files, 24 tests (55 on main). Cohort validation (Madden `PresentationId` carried as `player_id`), `LastFirst_<pgid>` names, manifest that keeps failures, `paint/build/save/check/install`, `--dry-run` touching no harness. **Its U1 contract check and the `_color` import target still need a live run** | `54684c89` |
| U5 | 3 | `tier-t-u5` | `tier-t-u5` (removed) | `merged` — 4 files, 37 tests (68 on main). `render_player`/`render_cohort`/`plan_cohort`/`write_review`, the `blender -b -P` script (EEVEE, Cycles CPU fallback), and the `preview` subcommand; a missing Blender is a per-player row, never a crash. **No real render yet — Blender is not installed** | `3f68ec36` |
| U1 | 1 | `tier-t-u1` | `tier-t-u1` (removed) | `merged` — 3 files, 35 tests (14 new). `duplicate-face` (per-type `DuplicateAsset`, `DuplicateRes` for the rest, name rewrite, `AddToBRT`, save, resources read back) and `export-mesh` (`FBXExporter.ExportFBX`); compiles clean, both reached by reflection. Plus an orchestrator fix: `PATH_ARGS` entries for both commands and a test that pins them. **Neither command has had a live call** | `005ec58b` |
| U1 (fix) | 1 | `u1-face-fixup` | `tier-t-u1-fixup` (removed) | `merged` — 3 files, 37 tests. The original U1 session came back after its merge and corrected it against the plugin IL: one duplication path (`DuplicationTool.DuplicateAsset` dispatches to the per-type extension and calls `AddToBRT` itself), `DuplicateRes` with `Enum.ToObject`, external `PointerRef`s repointed, `UpdateSBDTextures` given the real old-to-new `Guid` map, `export-mesh` passing the **MeshSet resource** and the plugin's option spelling (`FBX_2012`, `Centimeters`). **Still no live call** | `b769532b` |
| U6 | — | — | — | **Offline gap closed by the orchestrator.** The painter ships no detector, so `headshots/facescan/landmarks.py` was added: InsightFace `landmark_3d_68` behind an injectable detector, `detect()`/`canonical()`, a CLI, 13 tests. Proved end to end offline: canonical landmarks over five heads (agreement 0.061 of face width — one mask is close but not exact), a real headshot painted at 1024², and a `review.html`; the renders are still owed a mesh. **No PC used.** First identity measurement on the pilot face (ArcFace): painted vs headshot **0.435**, painted vs base 0.088, headshot vs base −0.133 — the warp carries the photo's identity and sheds the donor's, and 0.435 clears the plan's 0.35 floor on the texture alone. **Superseded twice, the numbers kept:** the 0.435 figure is a photo against its own warped pixels and was retired as likeness evidence (M-2581); Tier T's floor is now its own **0.32** (D46), not 0.35. | — |
| D33 | — | — | — | **JR's three rulings plus the live refusal, fixed offline by `builder-35` (2026-11-17).** **Q1(a):** `choose_base` no longer infers a tone — a `tone: null` head (no roster player owns it) is rejected for a player who has a tone and named in the reasons, `infer_texture_tone` stays as a measurement-only yardstick, and `check` writes the unknown tone into `qa.csv` (`base_tone` empty + the reason in `note`). **Q2(c):** the order is tone → base compatibility (hair:facial 2:1) → identity → asset name, so the ArcFace cosine (noise on a UV sheet, M-1648 F2) can no longer outvote the base's own hair; the pre-D33 composite is still recorded (`score`, and `match_score` in `qa.csv`). **Q4/F6(b):** `match` records `gen_fallback {count, reason, players}` in its summary, the reason on each affected player's `match`, and a `WARNING:`; `check` writes `base_source: gen_fallback` with that reason. **Build refusal:** `duplicate-face`'s prefix check now keys on the head's letters plus an optional `_<digits>`, so `abanikandaIsrael_22742_earrings_normal` belongs to `abanikandaIsrael_22741/` (the head that cost 2 of 12 faces, M-1838); `base_heads.head_leaf_parts` mirrors the rule and the library records `foreign_resources`. Offline only — one live `duplicate-face` still owed on that head. | in `main`, sha in M-1844 |
| Likeness (M-2466) | — | — | — | **`facescan-likeness-2` (Opus 5.5, 2026-11-24), on JR's word after the `buf_12` pilot scored ~0.16 against the 0.35 floor (M-2447/M-2449).** (1) **Calibration control** `calibrate.py` + `facescan_build calibrate`: 17 shipped scans rendered and scored against real ESPN photos of their own players — genuine mean 0.49 (median 0.56, min 0.26), rank 1 of 17 every time; impostors p95 0.13, max 0.20. The floor sits in the gap but 5/17 real scans fall under it; the U6 0.435 texture-vs-photo figure is retired as likeness evidence. The league's `static/players` headshots are AI faces, not likenesses of the real players (AI vs real 0.04). (2) **Diagnosis:** `buf_12`'s unpainted donors score 0.05 against the AI photos, the painted ones 0.08 — the UV-sheet warp moved almost no identity; on real photos it scored 0.42 on the player's *own* head (unpainted 0.49) and 0.11 on another, whose render still matched the donor (0.26); per-head UV landmarks changed nothing. (3) **Projection painter** `project.py` (now `paint`'s default; `--painter uv` keeps the old one): photo aligned to the head's own front render, back-projected through a `front_uv` texture-coordinate pass. Real photos: own head 0.55, other head 0.16. (4) **Likeness matching:** inside the tone bucket, **base compatibility (the inherited hair / facial-hair codes) ranks first**, and the donor's unpainted front-render cosine (0.8) + landmark shape (0.2) breaks a tie **inside** that compatibility rank — **compatibility ahead of likeness (D33 Q2(c), D101)**, likeness still computed and recorded on every candidate. The likeness-first order that landed on `199055b3` was reverted in `9890cf87` (M-2542 F2); do not read this line as likeness-first. (5) **Library sampling** `library --spread --per-tone N --meshes` plus `views`. **`buf_12` front renders vs the AI headshots, before → after (library unchanged, 25 heads; buf_12 is real players, so under D101 this is a relative A/B, not a Tier T pass rate):** mean 0.076 → 0.218, max 0.167 → 0.322, rank 1 among the 12 photos 3 → 8; same-donor pairs (painter alone) Jackson 0.135 → 0.322, Bishop 0.163 → 0.316, Benford 0.167 → 0.257. Still 0/12 at 0.35: tone buckets hold 1–4 heads, so the library rebuild (PC-1 harness, `CLAIM · Madden PC-1` M-2540) is the next lever. Renders triage only (R9); no in-game capture was run. |
| Likeness follow-up (D101) | — | — | — | **`facescan-likeness-2`, 2026-11-24 (after JR's D101: Tier T is for generated players and is scored against their AI headshots).** Library rebuilt on PC-1: 117 heads (92 new textures, 94 meshes, 115 with roster tone, 0 mesh errors; claim M-2540, released M-2557); front views re-rendered with iris eyes for 113 (4 old heads have no mesh). Real-photo control unchanged with the eyes (0.49, rank 1 of 17). **AI-target calibration** (`calibrate --cohort`, `ai_calib_28`: 28 roster AI faces, 4 per tone): painted genuine mean 0.389, **rank 1 of 28 for every player**; impostors mean 0.145, p95 0.299, max 0.375; unpainted donors 0.126 (rank 1 for 7). AI faces resemble each other (stranger photo pairs mean 0.37), so a fixed 0.35 alone passes 8 stranger pairs and fails 6 genuine ones: **proposed gate for JR at the time — cosine ≥ 0.30 and rank 1 in the cohort.** **Answered by D46 (2026-11-24): Tier T takes its own floor, `TIER_T_FLOOR` = 0.32**; the rank-1 half is still not in code, and the in-game measurement is still owed. Also M-2542 F3 (a live eye check; no eye texels refuses) and F4 (photo provenance; cohort scoring is now `calibrate --cohort`). |
| Audit follow-up (M-2564, M-2583) | — | — | — | **`facescan-likeness-2`, 2026-11-24.** M-2564 F1: the 0.076 → 0.319 on `buf_12_v2` stacks painter+matching (→ 0.218), iris eyes (+0.003) and `tone_match` off (+0.10); the eyes are cosmetic for the score, and the ablation rows are saved beside the cohort. F2: buf_12 numbers relabelled as a relative A/B. F3: `tone_match=True` means `"full"` again, other non-strings refused. F4: spec signature fixed. F5: the iris test asserts the ramp → base-colour link and its stops (fails with the link removed). F6 and N2: the spec says to repaint after `views --refresh`, and which lid texels the check cannot see. N1: margin 0.004–0.17. |
| Floor (D46) | — | — | — | **JR, 2026-11-24: "It should take its own 0.32" — Tier T gets its own floor, `TIER_T_FLOOR = 0.32` (`tools/facescan_build.py`), rather than inheriting the 0.35 calibrated on real-photo scans.** `check` (its `--threshold` default) and `calibrate --cohort` read it; `COSINE_FLOOR` 0.35 now lives only on the real-photo control (`calibrate --photos`). `calibrate.py`'s `floor=` default stays 0.35 because both of its callers pass their own floor and it is not a Tier T floor. The AI-target numbers are Blender renders and the Blender→in-game conversion is **−11.4%**, so **the in-game floor at the shipping build is still owed one measurement** (PC-1 after JR's update; PC-2 is on the new build). Documentation sweep in the same pass: §2.7's pass line, the U6 row and the likeness row above, `PROJECT_SPEC.md` §2.24 and both layout rows. | in `main`, sha in `builder-103`'s fix NOTICE |
| In-game (Tier T) | — | — | — | **`facescan-ingame-capture` + `builder-h3` + `builder-h4` + `builder-h6` (2026-11-28): the duplicate resolves; the painted texture did not render (H1-class) due to `references_rewritten: 0` (`MmcHarness.cs:3277`), fixed and verified offline via T2 read-back.** Clean `buf_12_v2` pass on `CAREER-TUNE-FC06` (`Mu Faces`, `Mu_Buf12v2_b3487916`, driver sha `2a59df30…cc45`) captured 9/12 (`Latu` `not_on_roster` Practice Squad; `Doman`/`Durant` `crop_refused` on dark-skin renders; `Bell` `no face detected in the head crop`): **8 scored mean 0.0518, 0/8 ≥ 0.32** (Bishop `213` re-scored to `0.1055` at `(1122,118,1414,554)` under `NECK_OVERSHOOT_MAX_SHARE = 0.04`; same-8 Blender mean **`0.3429`**, 12-player mean `0.3198`; D101 conversion check on real players). Every scored capture matched its **v2 donor's unpainted `front.png`** (`0.3715–0.7070` vs `0.2267–0.4486` painted). The `Mu Base` (faces-off) control (`152, 66, 518`) proved `PLYR_ASSETNAME` **does** resolve to the duplicate (`Mu Faces` vs `Mu Base` crops `0.0710 / 0.2724 / −0.0223`, switching from `gen_*` to the donor head). Offline T2 + `.fbmod` BRT diagnosis (`builder-h4`, `t2_diag/before/`) proved `brt_updated: true` and `sbd_updated: true`, while **`references_rewritten: 0`** (`MmcHarness.cs:3277`, comparing old `ClassGuid` against newly generated `asset.RootInstanceGuid`) left `ObjectBlueprint.Object.Mesh` pointing at the donor `_mesh`. **Harness + gate fix (`builder-h6`):** `MmcHarness.cs` `StringReferences` compares against the source asset's `OldRootGuid` (plus mapped exported subobjects) with `EbxWriterRiff.GetClass` raw-RIFF fallback wired, emits separate `pointers_rewritten` / `strings_rewritten`, and `tools/facescan_build.py` (`_validate_duplicate`) gates on `pointers_rewritten > 0`. |
| `r3`/`r4` + plugin alignment, subtree MVDB suspicion, and `r5` PASS | — | — | — | **`r3`/`r4` PC-1 verification, `DuplicatePlayerFaceMenuExtension` alignment, the suspected subtree `MeshVariationDb_Win32` cause, `M-2871` (`B1`–`B3`, 2026-11-28/29) and the `r5` PASS (`M-2885`, 2026-11-29).** `Mu_Buf12v2_b3487916_r3.fbmod` (`67,302,323` B, sha256 `4410546c…6137`, v`1.1-b3487916`, 12/12 built, `pointers_rewritten` 8–38, L3 SBD proof saved in `data/mod_builds/buf_12_v2_b3487916_r3/sbd_proof/sbd_verify.json` + `shaderblockdepot_33619955386171382695.res.bin`, 2,709 B) hit two findings: (1) launching over existing `ModData\Mu Faces` reproduced the Mod Manager apply-time 1,150-byte `FrostyModExecutor.Run` NRE (`crashlog_20261128_202743.txt`, not the in-game crash), cleared completely by deleting `ModData\Mu Faces` (4.92 min apply, `applied_mods.json` 18/18); (2) on `CAREER-TUNE-FC06`, entering `APPEARANCE` on Tyler Bass (`152`) rendered **no head** and crashed Madden (`0xC0000005` read at offset `0x20`, `Madden27.exe+0x556ac99`; 3 minidumps in `crash_dumps/` — **suspected**, not proven, without symbols). `dnfile` IL dump of `DuplicationPlugin.dll::DuplicatePlayerFaceMenuExtension` identified five divergences in `MmcHarness.cs::FaceDuplicate`: missing 9-type `unwantedTypes` + `rootcolor`/`tipcolor` skip (which had created **7–23 `*_brt` bundles per player — 8 on Bass**; 201 `BundleRefTableBlueprintBundle` and 165 `BundleRefTableBlueprint` duplicates across the cohort), fallback `DuplicateRes` loop, `DuplicationTool.DuplicateAsset`/`AddToBRT` BRT pollution instead of `MeshVariationDb.LoadVariations()` + direct `DuplicateAssetExtension` dispatch + scoped `BundleRefTableResourceV2.DupeAsset` (`ObjectBlueprint`/`TextureAsset` only, single `ModifyRes`), over-broad pointer/string rewrites, and unfiltered `UpdateSBDTextures`. Testing that alignment in the `r4` Bass smoke (`Mu_Buf12v2_b3487916_r4_bass.fbmod`) **still reproduced `0x14556ac99`** with an empty `0090_PLAYER_EDIT.png`, exposing a strong suspect — **suspected, not proven, until `r5` showed a head**: `IsChild` (`IndexOf('/', folder.Length + 1) < 0`) skipped both subfolder `MeshVariationDb_Win32` EBX assets under `anzalonealex_12613` (`<head>_playerhead_brt/MeshVariationDb_Win32` and `<head>_haircap_playerhead_brt/MeshVariationDb_Win32`). `FaceDuplicate` now uses subtree collection (`IsUnder`) plus JR's `M-2871` cleanup (`B1` `UpdateSBDTextures` parity, `B2` field-scoped OB/MVDB pointer rewrites with zero substring string rewrites, `B3` `brt_head_added` gate in `facescan_build.py`/`manifest.py`), pinned in `tests/test_mmc_harness.py` and `tests/test_facescan_build.py`. **`r5` then PASSED (`M-2885`):** `Mu_Buf12v2_b3487916_r5_bass.fbmod` on `CAREER-TUNE-FC06` rendered Bass's painted face with **zero crash**, scored ArcFace `0.2789` (vs `r2`'s `0.0228`, above his Blender render `0.2614`), the evidence the subtree miss was the cause; the symbol-less `0x556ac99` address stays unexplained. Post-`r5` `M-2881` cleanup: the MVDB rewrite is `Entries[0]`-only and throws on an unmapped mesh, and `N1`–`N3` are closed (`87ea97e9`, audited PASS `M-2898`). Full 12-player `Mu_Buf12v2` `r5` (`Mu_Buf12v2_b3487916_r5.fbmod`, `12/12` built, `370/370` encrypted payloads, `0` bogus `*_brt` bundles) launched in `5.57 min` (`applied_mods.json` `18/18`, `crashlog.txt` untouched) and captured on `CAREER-TUNE-FC06` with **0 crashes** (`M-2899`, `data/facescan/cohorts/buf_12_v2/qa_r5.csv`): `9` captured (`0.2641` mean vs `r2` `0.0518` `n=8`, paired Δ `+0.1977`, vs Blender `r2` `0.3508` Δ `-0.0868`; Christian Benford `0.3407` and Skyler Bell `0.3809` `OK`), `1` `not_on_roster` (`1454` Latu), `2` `crop_refused` (`644` Doman Jr, `676` Durant — rendered without crash on dark `addisonjordan_22693`). Installed `MmcHarness.exe` rebuilt from `87ea97e9` (`161,792` B, `2026-11-29 09:49`). **Tabled by JR (2026-11-29) to resume close-out checklist.** (`FACESCAN_IN_GAME_DIAGNOSIS.md` §5.1–§5.2, `MOD_INSTALL.md`). |
