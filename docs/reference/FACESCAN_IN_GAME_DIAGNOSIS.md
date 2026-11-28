# Tier T cyberfaces: the in-game path, and how to diagnose a likeness that does not score

**Written 2026-11-28 by `facescan-ingame-capture` (DeepSeek), after the first in-game pass on PC-1.**
**Audience:** the next builder or auditor who has to find out why the built faces do not look like their targets in Madden.
**Read with:** [`CYBERFACE_TIER_T_PLAN.md`](../in_progress/CYBERFACE_TIER_T_PLAN.md) (the design and its risk table),
[`MOD_INSTALL.md`](../MOD_INSTALL.md) (the pack, the launch route, and the 2026-11-28 run record),
[`MOD_BUILDING.md`](MOD_BUILDING.md) §8 (what a game patch breaks in a mod), and
[`OPEN_DECISIONS.md`](OPEN_DECISIONS.md) **D46** (the 0.32 floor) and **D101** (AI targets).
**State:** the pack applies and the mod is well-formed; **the game does not render the duplicated face**. §5 has the
measured proof, §7 the tests that finish the diagnosis, §9 the traps already paid for.

---

## 1. The claim this pipeline has to prove

> A generated Mu player, shown in Madden's `APPEARANCE → HEAD` panel, looks enough like his AI headshot that an
> ArcFace cosine between a crop of that panel and the headshot is **≥ 0.32** (D46), for a cohort of 12.

Everything below exists to produce that number honestly, and to make a failure point at one stage instead of at
"the faces don't work".

---

## 2. What the pipeline actually builds

**Tier T is texture-only.** No vertex moves: a shipped head is **duplicated** under a new asset name, its
`_color` texture is replaced with a projection of the player's AI headshot, and the save is pointed at the
duplicate. Geometry, normal map, hair meshes and the eye/lid/lip texels are the donor's.

```
cohort.json ─┬─ match   → base_asset per player (tone bucket → base compatibility → likeness tie-break)
             ├─ paint   → painted_r2/<asset>.png   (2048²/1024² projection through the head's front render)
             ├─ build   → duplicate-face + import-texture + export-mod  →  Mu_Buf12v2_b3487916.fbmod
             ├─ install → pack "Mu Faces" (Mu Base + the face build at highest priority)
             ├─ save    → a CAREER-TUNE-* copy with PLYR_ASSETNAME = <asset>
             ├─ launch  → JR's Task Scheduler task → Madden with that pack
             ├─ capture → APPEARANCE → HEAD frame per player, whole 16:9 screen
             └─ check   → head_crop() → ArcFace vs the headshot → qa.csv, floor 0.32
```

| Stage | Code | Where the state lives | The invariant it must hold |
|---|---|---|---|
| cohort | `headshots/facescan/cohort.py` | `data/facescan/cohorts/<name>/<name>.json` | `save` is `CAREER-TUNE-*`; ids unique; `asset_name = LastFirst_<pgid>` |
| library + views | `base_heads.py`, `project.py` | `data/facescan/base_heads/<asset>/{color.png,front.png,mesh.fbx,landmarks.json}` | every donor has a front render before it can be painted for |
| match | `match.py::choose_base`, `cohort.py::plan_matches` | the cohort JSON (`base_asset`, `match.reasons`) | tone bucket never crossed; compatibility (hair/facial) ranks above likeness (D33 Q2c, D101) |
| paint | `project.py::project_paint` (default) / `compose.py::paint` (`--painter uv`) | `painted_r2/<asset>.png` + manifest `png_sha256` | the eye/lid region is byte-identical to the base; the output is the base texture's own size |
| build | `tools/facescan_build.py::build_cohort` → `tools/mmc_harness/MmcHarness.cs::FaceDuplicate` | `data/mod_builds/<build>/manifest.json`; the `.fbproject` and `.fbmod` on the **Windows** side | the duplicate carries its own `_color` with a **new chunk**, and the playerhead bundle ref table names it |
| install | `tools/facescan_build.py::install_mod` | `manager_config.json` pack string + `Mods/Madden27/` | the pack's enabled face entry resolves to the file that was just built |
| save | `tools/facescan_build.py::save_cohort` (writes JSON for `pipeline/save_reader/save_writer.mjs`) | a new save `CAREER-TUNE-*` | one `PLYR_ASSETNAME` set per **built** player; the input save is never written |
| launch | `tools/madden_pilot` (`MU_LAUNCH_TASK`) | `ModData\<pack>\Data\mods.json` | the **applied tree** names the intended build — the config is not evidence |
| capture | `data/facescan/cohorts/buf_12/capture_buf12_pc1.py` (git-ignored) | `in_game/<player_id>.png` + `capture_report.json` | the frame is the `APPEARANCE → HEAD` page and contains a head render |
| check | `tools/facescan_build.py::check_cohort` + `headshots/facescan/ingame.py::head_crop` | `qa.csv`, `crops/<player_id>.png` | a frame that is not a head render is `OWED`, never scored |

### 2.1 The build in detail (the half that matters for this diagnosis)

`build_cohort` makes **one** `.fbproject` for the cohort and, per player:

1. `duplicate-face <project> <donor-folder> <LastFirst_N>` — `MmcHarness` (`tools/mmc_harness/MmcHarness.cs:2837`)
   runs MMC's Duplication plugin: every ebx in the donor head folder through
   `DuplicationTool.DuplicateAsset` (which dispatches per asset type and calls `AddToBRT` itself), every resource
   it did not cover through `DuplicateRes`, a name/`FileGuid` rewrite over the copies (`StringReferences`), a
   direct `AddToBRT(newMesh, oldMesh)` if `playerhead_brt` came back unmodified, and
   `DuplicatePlayerFaceMenuExtension.UpdateSBDTextures` so the duplicated mesh's **shader block** binds the
   duplicated textures. It returns `{ok, new_asset, folder, resources, resource_count, brt_updated,
   sbd_updated, sbd_note, references_rewritten}`.
2. `_validate_duplicate` (`tools/facescan_build.py:211`) asserts the contract: `new_asset` equals the save's name
   (case-insensitively), `folder` ends in it, and the resource list has a `_color` the painter can overwrite.
   **It discards `brt_updated`, `sbd_updated`, `sbd_note` and `references_rewritten`** — see §9.1.
3. `import-texture <project> <duplicate>_color <painted.png>` — PNG → the texture's own format (`BC7_SRGB`,
   1024², 11 mips, `first_mip 2` on this cohort) via MMC's `dxtex.dll`.

then one `export-mod` → `Mu_<Cohort>_b<build>.fbmod`.

**What a correct face carries** (measured on the community reference `PC_MODS/CYBERFACES/CyberfaceArchManning.fbmod`,
6.29 MB, 18 payloads): 5 ebx (`_mesh`, `_strand_hair`, `_strandbind_hair`, `_tipcolor`, `_rootcolor`), 6 res
(`playerhead_brt`, `_normal`, `_mesh` MeshSet, `_color`, `_tipcolor`, `_rootcolor`), and 7 chunks — two mesh
chunks, a **1,182,648-byte `_color` chunk (87,408 logical)** and a 4,757,688-byte `_normal` chunk.

**What ours carries** (`Mu_Buf12v2_b3487916.fbmod`, 67,299,600 B, 955 payloads, 12 faces): 620 ebx, 306 res, 201
bundle-adds, 135 chunks; a merged `content/common/logic/bundlereftables/playerhead_brt` (107,409 B stored) and
`playershaderpresets_brt` (22,535 B); and per face a **new `_color` chunk** — Bass's is
`a7fa627f-2122-8850-15db-0ba847de5601`, **1,202,744 stored / 87,408 logical**, the same logical size as the
reference's. We ship many more assets per face than the reference (the duplicate copies the donor folder's
`_st_preset*` family, blueprints and per-asset bundle refs), which is legal but is **not** how the community mod is
shaped — keep that in mind for §6 H3.

---

## 3. What is proven, what is not

| # | Statement | State | Evidence |
|---|---|---|---|
| P1 | The `Mu Faces` pack applies on build 3487916 with the face build at highest priority | **proven** | `ModData\Mu Faces\Data\mods.json`, 18/18 in order, `Mu_Buf12v2_b3487916` present, no stale `Mu_Buf12*`; `crashlog.txt` untouched (`MOD_INSTALL.md` 2026-11-28) |
| P2 | The 2026-11-18 apply NRE does not recur on this build | **proven for this pack** | same launch; one apply, no crashlog entry |
| P3 | The painted PNG reaches the project's `_color` texture faithfully | **proven** | `export-texture` from `buf_12_v2_b3487916.fbproject` vs `painted_r2/BassTyler_21170.png`: 1024² both, **corr 0.9992, mean abs diff 0.95/255** (BC7 + mip edge) |
| P4 | The exported mod carries a per-face `_color` chunk with a **new** GUID | **proven** | `fbmod_inspect`: 12 assets, Bass `a7fa627f…`, 1,202,744 / 87,408 logical |
| P5 | The capture route works end to end (load → roster → card → editor → APPEARANCE) | **proven**, 9/12 | `data/facescan/cohorts/buf_12/in_game/`, run dir `2026-11-28_113532_capture_buf12` |
| P6 | **The game renders the duplicated asset** | **DISPROVEN (§5)** | hair/mesh argument below, plus in-game cosines in the unpainted-donor band |
| P7 | `PLYR_ASSETNAME` is the field that makes a *generated* player use a new head asset | **open (R6)** | never verified before this run; this run's evidence says it is not sufficient |
| P8 | The duplicate's shader block binds the new texture (`sbd_updated`), and `playerhead_brt` carries the new name (`brt_updated`) | **unknown, never recorded** | `_validate_duplicate` drops both flags (§9.1) |
| P9 | The crop/measurement is sound for every captured frame | **partly disproven** | Bell's crop cut the chin (`no_face_detected`), Doman and Durant were refused (§9.3) |
| P10 | The painter/matcher can reach the floor *offline* | **partly** | Blender `buf_12_v2`: mean 0.3198, 6/12 ≥ 0.32 (`render_scores_r2.json`) |

---

## 4. The measured in-game result (2026-11-28)

Floor 0.32 (D46); target = the player's AI headshot (D101). `check --manifest
data/mod_builds/buf_12_v2_b3487916/manifest.json --in-game data/facescan/cohorts/buf_12/in_game`.

| player | in-game | Blender | delta | note |
|---|---|---|---|---|
| Tyler Bass | 0.0341 | 0.2614 | −0.2273 | |
| Jordan Hancock | 0.1048 | 0.3005 | −0.1957 | |
| Cole Bishop | 0.0656 | 0.4150 | −0.3494 | |
| Joe Andreessen | 0.0258 | 0.2971 | −0.2713 | |
| Christian Benford | 0.0673 | 0.3872 | −0.3199 | |
| Landon Jackson | 0.0863 | 0.3552 | −0.2689 | |
| Travis Clayton | −0.0758 | 0.3303 | −0.4061 | negative |
| Austin Corbett | 0.0393 | 0.3962 | −0.3569 | |
| Skyler Bell | — | 0.4147 | — | `no_face_detected` (chin cut) |
| Tommy Doman Jr | — | 0.2774 | — | crop refused (dim/backlit) |
| Zane Durant | — | 0.1266 | — | crop refused (dim/backlit) |
| Keleki Latu | — | 0.2755 | — | practice squad, `not_on_roster` |

**8 scored, mean 0.0434, 0 of 8 at 0.32.** The −11.4% Blender→in-game conversion (which came from one v1 face,
Benford 0.1670 → 0.148) **does not hold**: the in-game drop is 50–123%.

---

## 5. The diagnosis so far: the game is not rendering the duplicated face

Four independent readings say the mod is well-formed and the player is wearing **something else**:

1. **The texture is right.** Exporting `basstyler_21170_color` from the build project matches the painted PNG at
   corr 0.9992 (§3 P3). So "the painter's output never made it into the mod" is dead.
2. **The mod carries new per-face chunks** (87,408 logical bytes, new GUIDs, the same shape as a working community
   cyberface, §2.1). So "the assets are missing" is dead.
3. **The in-game head is not the donor's mesh either.** The duplicate copies the donor's *hair* meshes. Hancock and
   Bishop **share one donor** (`baileyjake_20480`, a bald head — see
   `data/facescan/base_heads/baileyjake_20480/front.png` and `preview_r2/HancockJordan_15316/front.png`), yet in
   game Hancock has a full swept head of hair and Bishop has a quiff with eye black
   (`in_game/974.png`, `in_game/213.png`). One duplicated asset cannot produce two different heads. Hancock's save
   row also carries `GenericHeadAssetName = gen_4_M_BD_02`, Bishop `gen_1_B_N_03`.
4. **The scores sit in the unpainted-donor band.** On AI targets an unpainted donor scores 0.05–0.13
   (`calibrate --cohort`, D46's evidence); the in-game faces score −0.076 to 0.105. A same-asset comparison (crop vs
   its own Blender render) is only **0.19–0.47** (Bass 0.466, Hancock 0.188, Bishop 0.237), and the crop is closer
   to the unpainted donor than to the painted render for two of the three.

**Conclusion:** the player model is falling back to his **generic head**. The duplicate exists in the bundle and in
the mod; the lookup that should pick it does not. That is R6 of the plan — "does the player model read
`PLYR_ASSETNAME`?" — and this run answers it: **on build 3487916, with a generated player, not by itself.**

Why that might be (to be tested, §7):

- **H1 — the shader block / BRT never took the new names.** `sbd_updated` false leaves the duplicated mesh bound to
  the *donor's* textures; a `playerhead_brt` that does not carry the new name leaves the game unable to resolve it.
  Both flags exist in the harness's reply and both are discarded by the build (§9.1).
- **H2 — the wrong field.** The community route never asks the game to *resolve a new name*: those mods ship assets
  under the **real player's existing head name** (`FolesNick_11214`), so `PLYR_ASSETNAME` already pointed at them.
  For a generated player the analogue is to point `GenericHeadAssetName` (`gen_*`, the field the model actually
  uses to choose the fallback head) at the duplicate, or to replace the player's own `gen_*` asset in place.
- **H3 — the bundle-add shape.** We add 3–5 `*_playerhead_brt` bundle resources per face; the reference adds none.
  If the game's head resolution reads bundles, our adds may be redundant at best and wrong at worst.
- **H4 — the measurement.** Even a correct face would be judged by a crop; Bell's chin was cut off and two frames
  were refused. This cannot explain 0.03 on a clean crop (Bass), but it must be fixed before any number is final.

---

## 6. Ranked hypotheses and the single test that separates them

| # | Hypothesis | Discriminating test | Cost |
|---|---|---|---|
| **H1** | The duplicate's **shader block** still binds the donor texture, or `playerhead_brt` does not carry the new name | **T2** below: read `sbd_updated`/`brt_updated` from a live `duplicate-face`; dump the duplicate's SBD referencing textures | 5 min, PC |
| **H2** | The game resolves the head through **`GenericHeadAssetName`**, not `PLYR_ASSETNAME` | **T3**: set `GenericHeadAssetName` on one clone to the duplicate's name, load, capture one frame; and/or replace one player's own `gen_*` asset in place | 25 min, PC |
| **H3** | The bundle-add set is wrong for head resolution | **T4**: build one face the community way — duplicate under the **player's own existing head name** (a `gen_*` or a real head) with no new name at all, apply, capture | 30 min, PC |
| **H4** | The crop/scoring changes the number | **T5**: fix `head_crop` geometry, re-score the same frames | 20 min, offline |

H1 and H2 are not exclusive; H2 is the one this run's hair evidence points at hardest.

---

## 7. The playbook (cheapest first, each with a decision point)

All commands assume the repo root, `.venv`, and WSL. Export on PC runs:

```bash
export MU_PILOT_LOCAL=1
export MADDEN_SAVES_DIR="/mnt/c/Users/jrere/Documents/Madden NFL 27/saves"
export MU_MMC_HARNESS="/mnt/c/Madden27Modding/MuHarness/MmcHarness.exe"   # default
```

### T1 — read what the built project says (no Madden, ~2 min per call)

```bash
# the built texture, straight from the project (this is how P3 was measured)
.venv/bin/python - <<'PY'
import sys; sys.path.insert(0,'.')
from tools.mod_builder.harness import run
proj=r"C:\Madden27Modding\MuCyberfaces\buf_12_v2_b3487916.fbproject"
run(["export-texture",
     "content/characters/player/players/b/basstyler_21170/basstyler_21170_color",
     r"C:\Madden27Modding\MuCyberfaces\export_basstyler_color.png"], timeout=800)
PY
# compare with data/facescan/cohorts/buf_12_v2/painted_r2/BassTyler_21170.png (corr > 0.99 expected)

# what the duplicated mesh actually references
.venv/bin/python - <<'PY'
import sys; sys.path.insert(0,'.')
from tools.mod_builder.harness import run
proj=r"C:\Madden27Modding\MuCyberfaces\buf_12_v2_b3487916.fbproject"
run(["ebx-dump",
     "content/characters/player/players/b/basstyler_21170/basstyler_21170_mesh",
     r"C:\Madden27Modding\MuCyberfaces\ebxdump_mesh.json", "--project", proj], timeout=800)
PY
# then: grep the JSON for basstyler_21170_color / anzalonealex_12613.
# MEASURED 2026-11-28: the mesh ebx has NO texture refs at all (TextureParameters empty); the binding
# lives in the ShaderBlockDepot res, which ebx-dump does not follow. Do not read "no refs" as "wrong".
```

**Decision:** texture faithful → the build half is fine, go to T2. Not faithful → the import is the bug; stop here.

### T2 — the flags the build throws away (PC, ~5 min)

```bash
.venv/bin/python - <<'PY'
import sys, json; sys.path.insert(0,'.')
from tools.mod_builder.harness import run
# a NEW project path, so the destination does not already exist
proj=r"C:\Madden27Modding\MuCyberfaces\scratch_h1.fbproject"
r = run(["duplicate-face", proj, "anzalonealex_12613", "ScratchBass_99999"], timeout=800)
print(json.dumps({k: r.get(k) for k in
      ("ok","new_asset","folder","resource_count","brt_updated","sbd_updated","sbd_note","references_rewritten")},
      indent=1))
PY
```

**Decision:**
- `sbd_updated: false` (or a `sbd_note`) → **H1 confirmed**: the duplicate's shader block keeps the donor's
  textures. Fix `UpdateSbd` to receive only `_mesh` entries (audit-16 F2-2,
  `data/audit_reports/audit-16/experiments-facescan/report.md:231`), rebuild, re-run the cohort.
- `brt_updated: false` → the new name never joined `playerhead_brt`; fix `AddToBRT` and rebuild.
- both true → go to T3.

`brt_updated` has a known **false-positive**: it reports `IsModified` after duplication, so a project that already
had a modified table reports true even when this face was not added (`data/commit_audits/2026-11-13_…a7226fb..00fdbd5.md:66`).
Use a fresh project for T2.

### T3 — is the resolving field `PLYR_ASSETNAME` or `GenericHeadAssetName`? (PC, ~25 min)

The clone already exists and already carries every asset name (`CAREER-TUNE-FC05`, and `PLYR_ASSETNAME =
BassTyler_21170` on Bass). Write **`GenericHeadAssetName`** for one player on a fresh clone and compare the frame
with the same player under `PLYR_ASSETNAME` alone (which the 2026-11-28 run already captured):

```bash
# 1. one clone, one player, one field — on a COPY, never CAREER-MU*
python3 -m tools.madden_pilot clone-save --from CAREER-TUNE-BUFV1 --to CAREER-TUNE-H2A
# 2. write GenericHeadAssetName (save_writer "set"; read it back with pc_save_reader)
node pipeline/save_reader/save_writer.mjs "<saves>/CAREER-TUNE-H2A" \
     <edits.json with {"players":[{"pgid":21170,"set":{"GenericHeadAssetName":"BassTyler_21170"}}]}> \
     --out "<saves>/CAREER-TUNE-H2B"
node pipeline/save_reader/pc_save_reader.mjs "<saves>/CAREER-TUNE-H2B" --out /tmp/h2b.json
# 3. claim the PC on the board, launch "Mu Faces" through JR's task, capture only Bass
.venv/bin/python data/facescan/cohorts/buf_12/capture_buf12_pc1.py \
    --run-dir data/pilot_runs/$(date +%Y-%m-%d_%H%M%S)_h2b --only 152 --load CAREER-TUNE-H2B
# 4. compare: same head as in_game/152.png (field is wrong) or a different one (field is the lookup)
```

**Decision:** a different head with the painted face → **H2 confirmed**; update `save_cohort` to write that field
(and the plan's R6 answer), then re-run the cohort. Same head → H2 dead, go to H3.

### T4 — the community shape (PC, ~30 min)

Duplicate under the **player's own existing head name** (`gen_1_B_N_01` is rejected by the plugin — `gen_*` is not
a `LastFirst_<digits>` head, so use the player's PLYR_ASSETNAME if it is a real head, or a `LastFirst_` donor name
the save already points at). Apply, capture. If that face appears, the failure is in *resolving a new name*, not in
the duplicate, and the pipeline needs either the field from T3 or a per-player in-place replace.

### T5 — the measurement (offline, ~20 min)

- `head_crop` (`headshots/facescan/ingame.py:218`) refuses a **dim, backlit** render whose head merges into the
  jersey (Doman, Durant) and can build a box **too short** when the head is close to the camera (Bell).
  A merged-head fallback was tried and **reverted**: it cropped the shoulder. The fix has to find the head's own
  width (the top band of the merged blob is head-wide: 230 and 248 px on those two frames, aspect 2.1–2.3), not
  the widest run in the whole blob.
- The neck allowance added on 2026-11-28 (`NECK_TOP_MAX_SHARE`, `NECK_HEIGHT_MAX_SHARE`) is what lets a legitimate
  head-plus-neck blob 2 px past `BLOB_BOTTOM_MAX_SHARE` through; keep it.
- After any crop change: `python3 -m pytest -m "not integration" tests/test_facescan_check_crop.py` (11 tests), then
  re-score the same frames — the numbers must move only for the frames that were refused or cut.

---

## 8. Reproducing the whole run (the exact 2026-11-28 sequence)

```bash
export MU_PILOT_LOCAL=1
export MADDEN_SAVES_DIR="/mnt/c/Users/jrere/Documents/Madden NFL 27/saves"
export MU_LAUNCH_TASK="Mu Madden Launch Mu Faces"

# 0. the save: a CAREER-TUNE clone that opens as the Buffalo (BUF on team index 2)
node pipeline/save_reader/pc_save_reader.mjs "$MADDEN_SAVES_DIR/CAREER-TUNE-FC05" --out /tmp/fc05.json
#    check franchise user team = BUF and all 12 PLYR_ASSETNAMEs

# 1. launch (JR's elevated task; the pilot reads the task's XML and refuses a pack it does not name)
.venv/bin/python -m tools.madden_pilot launch --pack "Mu Faces" --timeout 900 --launch-grace 240

# 2. the applied tree is the proof
python3 - <<'PY'
import json
tree=json.load(open(r"/mnt/c/Program Files/EA Games/Madden NFL 27/ModData/Mu Faces/Data/mods.json"))
print(len(tree), [r["file_name"] for r in tree if r["file_name"].startswith("Mu_")])
PY

# 3. capture (game on a hub; --load only when it is not already loaded)
.venv/bin/python data/facescan/cohorts/buf_12/capture_buf12_pc1.py \
    --run-dir data/pilot_runs/$(date +%Y-%m-%d_%H%M%S)_capture_buf12

# 4. score — POINT --manifest AT THE BUILD YOU APPLIED
python3 -m tools.facescan_build check \
    --cohort data/facescan/cohorts/buf_12/buf_12.json \
    --in-game data/facescan/cohorts/buf_12/in_game \
    --manifest data/mod_builds/buf_12_v2_b3487916/manifest.json

# 5. close gracefully, then release the PC on the board
.venv/bin/python -m tools.madden_pilot quit --franchise TUNE-FC05
```

`CAREER-TUNE-FC05` is byte-unchanged by a capture (`4ded5fc3…a5ca4d`); Madden writes its own
`CAREER-TUNE-FC05-AUTOSAVE`. The build project, the `.fbmod`, and the exported textures are under
`C:\Madden27Modding\MuCyberfaces\`.

---

## 9. Defects and traps already paid for

### 9.1 The build never checks the two flags that decide resolution

`_validate_duplicate` (`tools/facescan_build.py:211-253`) returns `{new_asset, folder, resources, color_resource}`
and **drops `brt_updated`, `sbd_updated`, `sbd_note`, `references_rewritten`**, so no manifest row records them and
the build cannot fail on a duplicate whose shader block still points at the donor. Audit-16 flagged the same gap
from the other side (`data/audit_reports/audit-16/experiments-facescan/report.md` F2-1/F2-2): `duplicate-face`
reports only `{type, name}` per resource (no `chunk_id`/`chunk_added`), `UpdateSbd` is handed **all** duplicated ebx
because a `List<EbxAssetEntry>` parameter makes `IsInstanceOfType` always true, and a texture entry passed as a mesh
can throw into `sbd_note` and leave the SBD on the vanilla textures. **Fixing this — report the flags, assert
`sbd_updated: true`, pass only `_mesh` entries, and fail the build on a shared/non-added `_color` chunk — is the
first code change the next builder should make**, because it turns a silent wrong look into a build error.

### 9.2 `check` scores against the cohort's own manifest unless told otherwise

The default `--manifest` is `data/facescan/cohorts/<name>/manifest.json`, which can be a **different, older
build's**. On this cohort it still recorded the v1 build's two `duplicate-face` failures, and two captured players
read as "build failed" until `--manifest` named the v2 build. Always pass the manifest of the build you applied.

### 9.3 The crop

`head_crop` (`headshots/facescan/ingame.py:218`) needs the page's chrome (`HEAD` plate white, `PHYSIQUE` dark,
`APPEARANCE` tab lit) **and** a lit, head-shaped region wholly above `BLOB_BOTTOM_MAX_SHARE` (0.62 of the frame),
4–30 % of the frame wide, aspect 0.5–1.5. Measured failures:

- **dim, backlit renders** (Doman, Durant): the face joins the lit jersey into one wide flat region (329×155,
  625×269, aspect 2.1–2.3) and no head-shaped blob survives. The head is at the top of that region, ~230–248 px
  wide (head-scale) — a fix has to measure **that band**, not the widest run in the blob (a first attempt did the
  latter and cropped the shoulder).
- **close camera** (Bell): the box is built from the blob's **width** (`0.65 w` either side, `0.60 w` above,
  `1.35 w` below), so a blob whose width is under-read gives a box shorter than the chin → `no_face_detected`.
- **the neck allowance is load-bearing**: a legitimate head-plus-neck blob on PC-1 was 2 px past 0.62, and
  `NECK_TOP_MAX_SHARE`/`NECK_HEIGHT_MAX_SHARE` are what admit it without admitting a torso (there is a test for
  each, `tests/test_facescan_check_crop.py`).

### 9.4 The capture driver was never run before 2026-11-28 — and six things were wrong

`data/facescan/cohorts/buf_12/capture_buf12_pc1.py` (git-ignored, on disk with all six fixes) needed, in order:

1. `highlight("ROSTER")` before `confirm_on("HUB_ROSTER", "ROSTER")` — MANAGE ROSTER opens on **ADJUST LINEUP**,
   and the catalog's own `ROSTER_LIST` exit is `[highlight ROSTER, confirm ROSTER]`.
2. The roster scan must match the **selected** row, not any visible surname (the list shows rows below the cursor:
   `T.Bass` was found while `R.Davis` was outlined).
3. `confirm_on("ROSTER_LIST", "VIEW PLAYER CARD")` cannot work — that label is the **footer legend**; pass the
   outlined row's own OCR name (`T.Bass`), which the border read can name.
4. The player card queues **several** first-open tips ("Key Player Details", "Status Bar", … four in a row); only
   `dismiss()` may take them, and `leave_card` must not press Back when no card was opened (it landed on
   `QUIT_CONFIRM`).
5. The card rail is **not fixed per player** (`SET`/`REMOVE AS CAPTAIN`, `REMOVE FROM TRADE BLOCK`, `MOVE TO
   PRACTICE SQUAD` before EDIT PLAYER, a trailing `RESTRUCTURE CONTRACT`), so `Pilot.rail_walk` refuses it — walk by
   the **outlined card's own words**.
6. EDIT PLAYER **loads** the editor (wait for `PLAYER_EDIT`), and **APPEARANCE is one `Z` from PLAYER INFO** — five
   `C` presses get swallowed and leave a `MENU_FRAGMENT` that no route starts from.

### 9.5 `-launch <pack>` moves `SelectedPack`

Contrary to `MOD_INSTALL.md` §4, the 2026-11-28 launch left `Games.Madden27.Options.SelectedPack` on `Mu Faces`.
It was restored to `Mu Test` with MMC closed and the four pack fingerprints re-verified. Check it after any
`-launch`, and restore it if JR's dropdown should not move.

---

## 10. Where everything lives

| What | Path |
|---|---|
| pipeline code | `headshots/facescan/{cohort,match,base_heads,project,compose,warp,landmarks,ingame,manifest,preview,calibrate,blender_render}.py` |
| runner CLI | `tools/facescan_build.py` (`library|views|calibrate|match|paint|build|save|check|install|preview`) |
| harness | `tools/mmc_harness/MmcHarness.cs` (`FaceDuplicate` at 2837, `UpdateSbd` at 3026), `tools/mmc_harness/README.md` |
| harness wrapper | `tools/mod_builder/harness.py` (`MU_MMC_HARNESS`, default `/mnt/c/Madden27Modding/MuHarness/MmcHarness.exe`) |
| cohort | `data/facescan/cohorts/buf_12/` — `buf_12.json`, painted set, `in_game/<id>.png`, `qa.csv`, `crops/`, the driver |
| v2 paint/render | `data/facescan/cohorts/buf_12_v2/{painted_r2,preview_r2,render_scores_r2.json,manifest_r2.json}` |
| sandbox heads | `data/facescan/base_heads/<asset>/{color.png,front.png,front_uv.png,mesh.fbx,landmarks.json}` |
| build record | `data/mod_builds/buf_12_v2_b3487916/manifest.json` (rows: player, base, png sha, ok/error) |
| PC build | `C:\Madden27Modding\MuCyberfaces\{buf_12_v2_b3487916.fbproject, Mu_Buf12v2_b3487916.fbmod}` |
| applied pack | `C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Faces\` |
| reference mod | `PC_MODS/CYBERFACES/CyberfaceArchManning.fbmod` (inspect with `python3 -m tools.fbmod_inspect`) |
| audit lead | `data/audit_reports/audit-16/experiments-facescan/report.md` (F2-1, F2-2) |

Git-ignored: everything under `data/` (cohorts, builds, runs). Tracked: the pipeline, the harness, the docs.

---

## 11. Rules that do not bend

- **The applied tree is the only proof of what launched** (`ModData\<pack>\Data\mods.json`), never the config.
- **A capture save is `CAREER-TUNE-*`**, cloned from a patched TUNE save; `CAREER-MU*` is never written, and a
  capture never writes an appearance edit (leave through Back → **DISCARD CHANGES**, never the default SAVE).
- **No league pack, no season, no supersim** in a face run; `FranchiseMod2.2` stays off.
- **Claim `Madden PC-1` on the board** before touching the box and release it when the game is closed.
- **MMC closed before any `manager_config.json` write**, with a byte-identical backup.
- **No score is better than a wrong one**: a refused frame is `OWED` with its reason, never a guess.
- **The floor is 0.32** (D46) against **AI headshots** (D101); 0.35 belongs to the real-photo control only.

---

## 12. Appendix — the `buf_12` cohort and its build

| pgid | player | asset | donor base | tone | Blender | in-game |
|---|---|---|---|---|---|---|
| 152 | Tyler Bass | `BassTyler_21170` | `anzalonealex_12613` | 1 | 0.2614 | 0.0341 |
| 974 | Jordan Hancock | `HancockJordan_15316` | `baileyjake_20480` | 2 | 0.3005 | 0.1048 |
| 213 | Cole Bishop | `BishopCole_14958` | `baileyjake_20480` | 2 | 0.4150 | 0.0656 |
| 66 | Joe Andreessen | `AndreessenJoe_1317` | `bostondenzel_1833` | 3 | 0.2971 | 0.0258 |
| 190 | Christian Benford | `BenfordChristian_22487` | `bostondenzel_1833` | 3 | 0.3872 | 0.0673 |
| 1199 | Landon Jackson | `JacksonLandon_15174` | `allgeiertyler_22315` | 4 | 0.3552 | 0.0863 |
| 461 | Travis Clayton | `ClaytonTravis_1130` | `bynumcamryn_21447` | 5 | 0.3303 | −0.0758 |
| 1454 | Keleki Latu | `LatuKeleki_4785` | `bynumcamryn_21447` | 5 | 0.2755 | practice squad |
| 518 | Austin Corbett | `CorbettAustin_13177` | `brownderrick_21286` | 6 | 0.3962 | 0.0393 |
| 184 | Skyler Bell | `BellSkyler_1853` | `tatecarnell_16186` | 6 | 0.4147 | crop |
| 644 | Tommy Doman Jr | `DomanJrTommy_16177` | `addisonjordan_22693` | 7 | 0.2774 | crop |
| 676 | Zane Durant | `DurantZane_16219` | `addisonjordan_22693` | 7 | 0.1266 | crop |

**Build facts:** `Mu_Buf12v2_b3487916.fbmod`, title *Mu Cyberfaces buf_12 v2*, version `1.0-b3487916`,
**67,299,600 B**, sha256 `619124ac…4e82`, **955 payloads**, built 12/12 with 0 failed from the current projection
painter at `d8235de1`; project `buf_12_v2_b3487916.fbproject` (98 MB). The v1 build
(`Mu_Buf12_b3487916.fbmod`, 73,515,494 B, 1,071 payloads) carries the **old UV painter** and scores 0.0764 mean in
Blender — it is on disk, unnamed by any pack, and must never be the one applied.

**Two players sharing `baileyjake_20480` and `bynumcamryn_21447`** is what makes the hair argument in §5 work:
a duplicated head cannot show two different heads of hair.
