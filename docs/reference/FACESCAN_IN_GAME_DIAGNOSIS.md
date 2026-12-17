# Tier T cyberfaces: the in-game path, and how to diagnose a likeness that does not score

**Written 2026-11-28 by `facescan-ingame-capture` (DeepSeek), after the first in-game pass on PC-1.**
**Audience:** the next builder or auditor who has to find out why the built faces do not look like their targets in Madden.
**Read with:** [`CYBERFACE_TIER_T_PLAN.md`](../done/CYBERFACE_TIER_T_PLAN.md) (the design and its risk table),
[`MOD_INSTALL.md`](../MOD_INSTALL.md) (the pack, the launch route, and the 2026-11-28 run record),
[`MOD_BUILDING.md`](MOD_BUILDING.md) §8 (what a game patch breaks in a mod), and
[`OPEN_DECISIONS.md`](OPEN_DECISIONS.md) **D46** (the 0.32 floor) and **D101** (AI targets).
**State:** `Mu_Buf12v2_b3487916_r3.fbmod` (67,302,323 B, v`1.1-b3487916`, 12/12 built with `pointers_rewritten` 8–38 and saved L3 SBD proof in `data/mod_builds/buf_12_v2_b3487916_r3/sbd_proof/`) applied cleanly after deleting stale `ModData\Mu Faces` (which had triggered the Mod Manager apply-time 1,150-byte `FrostyModExecutor.Run` NRE), then crashed Madden (`0xC0000005` read at offset `0x20`, `Madden27.exe+0x556ac99`) with **no head rendered** on Tyler Bass (`152`). `dnfile` IL inspection of `DuplicationPlugin.dll::DuplicatePlayerFaceMenuExtension` identified **five divergences** in `MmcHarness.cs::FaceDuplicate` (duplicating 9 unwanted EBX types including 7–23 `*_brt` bundles per player — 8 on Bass — fallback `DuplicateRes`, `DuplicationTool.DuplicateAsset`/`AddToBRT`, over-broad pointer/string rewrites, and unfiltered `UpdateSBDTextures`). Removing those divergences for the `r4` Bass single-player smoke (`data/mod_builds/buf_12_v2_b3487916_r4_bass/`) **still reproduced** `0x14556ac99` with an empty `0090_PLAYER_EDIT.png`, exposing the `r4` crash's leading suspect: `IsChild` (`IndexOf('/', folder.Length + 1) < 0`) skipped both subfolder `MeshVariationDb_Win32` EBX assets under `anzalonealex_12613` (`<head>_playerhead_brt/MeshVariationDb_Win32` and `<head>_haircap_playerhead_brt/MeshVariationDb_Win32`). That was **suspected, not proven, until `r5` showed a head**; the `r5` Bass smoke at `f61870dd` (2026-11-29) then passed with zero crash and rendered the painted face cleanly (`0.2789` ArcFace cosine vs `r2`'s `0.0228`, and above Bass's own Blender render `0.2614`; M-2885), which is the evidence that the subtree miss was the cause. `FaceDuplicate` now uses subtree collection (`IsUnder`) plus JR's `M-2871` cleanup (`B1` `UpdateSBDTextures` parity, `B2` field-scoped OB/MVDB pointer rewrites with zero substring string rewrites, `B3` `brt_head_added` gate; §5.1–§5.2).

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

1. `duplicate-face <project> <donor-folder> <LastFirst_N>` — `MmcHarness` (`tools/mmc_harness/MmcHarness.cs::FaceDuplicate`)
   matches MMC's `DuplicationPlugin.dll::DuplicatePlayerFaceMenuExtension` (2026-11-28 IL alignment +
   2026-11-29 `r4` subtree MVDB fix & `M-2871` `B1`–`B3`, §5.1–§5.2): scans the full folder subtree via
   `IsUnder` (`StartsWith(folder + "/")`, capturing subfolder `MeshVariationDb_Win32` EBX assets), loads
   `MeshVariationDb` if needed, skips the plugin's 9 `unwantedTypes` (`BundleRefTableBlueprint*`,
   `StrandHair*`, `*Shader*Preset`, `GpuDeformBaseMeshAsset`) plus `rootcolor`/`tipcolor`, dispatches each
   remaining EBX directly to its matching `DuplicateAssetExtension` subclass via `TypeLibrary.IsSubClassOf`
   (no `DuplicationTool.DuplicateAsset`, no fallback `DuplicateRes`), adds ONLY `ObjectBlueprint` and
   `TextureAsset` duplicates to `playerhead_brt` via `BundleRefTableResourceV2.DupeAsset` + a single
   `AssetManager.ModifyRes(brtEntry.ResRid, headBrt)` when `brt_added_count > 0` (emitting `brt_head_added`),
   rewrites external `PointerRef`s strictly on the plugin's `ObjectBlueprint` (`Object.Internal.Mesh`) and
   `MeshVariationDatabase` (`Entries[0].Mesh`, `Entries[0].Materials[].Material`, `Entries[0].Materials[].MaterialVariation.Internal.Shader.TextureParameters[].Value`)
   fields with zero substring string rewrites (`B2`), throwing when `Entries[0].Mesh` is unmapped, and runs `UpdateSBDTextures` unconditionally once
   whenever duplicated `SkinnedMeshAsset` entries exist (`B1`, behaviourally identical to the plugin). It returns `{ok, new_asset,
   folder, resources, resource_count, brt_updated, brt_head_added, brt_added_count, sbd_updated, sbd_note,
   references_rewritten, pointers_rewritten, strings_rewritten, skipped_unwanted_count, resources_copied: 0}`.
2. `_validate_duplicate` (`tools/facescan_build.py:247`) asserts the contract: `new_asset` equals the save's name
   (case-insensitively), `folder` ends in it, the resource list has a `_color` the painter can overwrite, and the
   build-time resolution flags (`brt_updated`, `brt_head_added is True`, `sbd_updated`, empty `sbd_note`,
   `references_rewritten > 0`, and `pointers_rewritten > 0`) all pass, preserving them plus `brt_added_count` and
   `skipped_unwanted_count` in `manifest.json` (`duplicate`) — see §9.1.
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
| P2 | The 2026-11-18 apply NRE (`FrostyModExecutor.Run`, 1,150 B) root cause | **proven (`r3`, 2026-11-28)** | Launching `r3` over an existing `ModData\Mu Faces` tree reproduced the exact 1,150 B `FrostyModExecutor.Run` NRE (`crashlog_20261128_202743.txt`) despite 0 header/chunk/bundle diffs vs `r2`; deleting `ModData\Mu Faces` made `\Mu Madden Launch Mu Faces` apply cleanly in 4.92 min (`applied_mods.json` 18/18) |
| P3 | The painted PNG reaches the project's `_color` texture faithfully | **proven** | `export-texture` from `buf_12_v2_b3487916.fbproject` vs `painted_r2/BassTyler_21170.png`: 1024² both, **corr 0.9992, mean abs diff 0.95/255** (BC7 + mip edge) |
| P4 | The exported mod carries a per-face `_color` chunk with a **new** GUID | **proven** | `fbmod_inspect`: 12 assets, Bass `a7fa627f…`, 1,202,744 / 87,408 logical |
| P5 | The capture route works end to end (load → roster → card → editor → APPEARANCE) | **proven**, 9/12 | `data/facescan/cohorts/buf_12/in_game/`, run dir `2026-11-28_113532_capture_buf12` |
| P6 | **The game resolves the duplicated asset (`ObjectBlueprint`), though the painted `_color` does not render** | **PROVEN (`Mu Base` control)** | `Mu Faces` renders each player's v2 donor head (`0.3715–0.7070` vs `0.2267–0.4486` painted); `Mu Base` drops `152, 66, 518` back to `gen_*` (`0.0710 / 0.2724 / −0.0223`). Hancock (`974`) and Bishop (`213`) share `baileyjake_20480` and show the **same** hair in `in_game/974.png` and `213.png`; `baileyjake_20480` has `_hair`/`_haircap` in the index (`front.png` looks bald only because `blender_render.py` hides non-head accessories/hair) |
| P7 | `PLYR_ASSETNAME` makes a *generated* player resolve the duplicated asset | **proven** | `Mu Base` faces-off control (`d56716a0`, `152, 66, 518`) — `PLYR_ASSETNAME` switches from `gen_*` to the donor mesh |
| P8 | Why the painted `_color` never renders: `brt_updated`, `sbd_updated`, and `references_rewritten` | **proven offline + fixed (`t2_diag/{before,after}/`, `builder-h4` + `builder-h6`)** | `Mu_Buf12v2_b3487916.fbmod` carries `playerhead_brt` (107,409 B), `playershaderpresets_brt` (22,535 B), `_color` + chunk (`a7fa627f…`), `_mesh`, and `ShaderBlockDepot`. Saved pre-fix T2 (`data/facescan/cohorts/buf_12_v2/t2_diag/before/`) returned **`brt_updated: true`, `sbd_updated: true` (no `sbd_note`), `references_rewritten: 0`**, with `.Object.Mesh` still on `anzalonealex_12613_mesh` (`3a766c3d…` / `5565ba17…`). Saved post-fix T2 (`data/facescan/cohorts/buf_12_v2/t2_diag/after/`) after fixing `MmcHarness.cs:3277` (`OldRootGuid`) returned **`pointers_rewritten: 10`, `strings_rewritten: 0`, `modify_ebx_count: 10`, `raw_riff_count: 0`**, `.Object.Mesh` → `basstyler_21170_mesh` (`3a090697…` / `81fd3c47…`), and clean throwaway `.fbmod` export (`4,924,613` B, 53 records, 0 unencrypted) |
| P9 | The crop/measurement is sound for every captured frame | **partly disproven** | Bell's crop cut the chin (`no_face_detected`), Doman and Durant were refused (§9.3), and Bishop's `213.png` picked a shoulder blob (`423×294` at `0.450H..0.722H`) before `NECK_OVERSHOOT_MAX_SHARE = 0.04` fixed it (`1122,118,1414,554` → `0.1055`, 8-player `buf_12_v2` mean `0.0518`, `buf_12_v2/qa.csv`) |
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

## 5. The diagnosis: the duplicate resolves, the painted texture does not render (`references_rewritten: 0`)

Four findings establish why the built faces render their unpainted donor textures instead of the painted PNGs:

1. **The texture is right.** Exporting `basstyler_21170_color` from the build project matches the painted PNG at
   corr 0.9992 (§3 P3). So "the painter's output never made it into the mod" is dead.
2. **The mod carries new per-face chunks and BRT tables.** `Mu_Buf12v2_b3487916.fbmod` carries `playerhead_brt`
   (107,409 B stored), `playershaderpresets_brt` (22,535 B), and per-face `_color` chunks (87,408 logical bytes,
   new GUIDs, matching the community mod's `_color` logical size, §2.1) plus duplicated `_mesh` and `ShaderBlockDepot`
   resources.
3. **The `Mu Base` control (`builder-h3`, `d56716a0`) proves `PLYR_ASSETNAME` resolves to the duplicate (disproving R6).**
   Under `Mu Base` (no face mod), `152, 66, 518` render their generic heads (`gen_*`); under `Mu Faces`, all three
   switch to their v2 donor head shapes (`0.3715–0.7070` against the v2 donor's unpainted `front.png`, vs
   `0.2267–0.4486` against the painted render). *(Correction to the earlier draft: Hancock (`974`) and Bishop (`213`)
   show the **same** hair in `in_game/974.png` and `213.png`; `baileyjake_20480` carries `_hair`/`_haircap` in the
   index, and its Blender `front.png` looks bald only because `blender_render.py` hides non-head accessories/hair.)*
4. **Offline T2 (`builder-h4` + `builder-h6`, 2026-11-28) pins the exact mechanism to `references_rewritten: 0` (`MmcHarness.cs:3277`),
   not `UpdateSBDTextures` or `AddToBRT`, and verifies the fix via read-back.** Running `duplicate-face`
   (`anzalonealex_12613` → `BassTyler_21170`) against the pre-fix harness into a fresh `.fbproject`
   (**saved in `data/facescan/cohorts/buf_12_v2/t2_diag/before/`**) returned **`brt_updated: true`, `sbd_updated: true`
   (no `sbd_note`), and `references_rewritten: 0`**. Inspecting the resulting project confirmed `UpdateSBDTextures`
   **did** rewrite `basstyler_21170`'s `ShaderBlockDepot` (`shaderblockdepot_33619955386171382695` carries
   `basstyler_21170_color`'s new `FileGuid` and `RootInstanceGuid`, and `0` occurrences of the donor `_color` GUID
   remain — **builder-h4 run, not saved; save SBD res/dump at cohort rebuild**). However, pre-fix `StringReferences.Changed` (`MmcHarness.cs:3277`) checked
   `pr.External.ClassGuid != asset.RootInstanceGuid`, comparing the **old** asset's `RootInstanceGuid` against the
   **new** duplicated EBX's newly generated `RootInstanceGuid`, so **zero external `PointerRef`s were rewritten**:
   - `basstyler_21170` (`ObjectBlueprint`, the asset `PLYR_ASSETNAME` resolves) `.Object.Mesh` still pointed at
     `anzalonealex_12613_mesh` (`3a766c3d-163a-1b77-ba4a-b224c7ad5c06` / `5565ba17-c2b3-400a-bbf2-bef031c8c93e`);
   - `basstyler_21170_haircap` `.Object.Mesh` still pointed at `anzalonealex_12613_haircap_mesh` (`f2e4bc52-…`);
   - `basstyler_21170_playerhead_brt` `.Blueprint` still pointed at `anzaloneAlex_12613` (`b580b910-…`).
   After fixing `StringReferences` to compare against the source asset's `OldRootGuid` (plus mapped exported
   subobjects), emitting separate `pointers_rewritten` / `strings_rewritten`, wiring `EbxWriterRiff.GetClass`
   raw-RIFF fallback (`PatchExternalPointer`), and rebuilding `MmcHarness.exe`, post-fix T2 (**saved in
   `data/facescan/cohorts/buf_12_v2/t2_diag/after/`**) returned **`pointers_rewritten: 10`, `strings_rewritten: 0`,
   `pointers_rewritten_non_root: 0`, `pointers_skipped_non_root: 0`, `modify_ebx_count: 10`, `raw_riff_count: 0`**
   (zero assets hit `EbxWriterRiff.GetClass`), and `ebx-dump` confirmed `basstyler_21170` `.Object.Mesh` now equals
   `basstyler_21170_mesh` (`3a090697-8557-4855-adca-d23eab51fb82` / `81fd3c47-85dd-1fe7-574b-abddc782de83`),
   `basstyler_21170_haircap` `.Object.Mesh` equals `basstyler_21170_haircap_mesh` (`1a498053-…`), and
   `basstyler_21170_playerhead_brt` `.Blueprint` equals `basstyler_21170` (`eba77c87-…`), with throwaway `.fbmod`
   export (`4,924,613` B, 53 records, 0 unencrypted) passing `fbmod_inspect`.

**Conclusion (pre-`r3`):** In `Mu_Buf12v2_b3487916.fbmod` (`r2`), `PLYR_ASSETNAME` loaded our `ObjectBlueprint`
(`basstyler_21170`), whose `.Object.Mesh` still pointed at the donor's `SkinnedMeshAsset` (`anzalonealex_12613_mesh`),
so Madden rendered the donor's mesh and unpainted `_color` texture while our duplicated `_mesh`, updated
`ShaderBlockDepot`, and painted `_color` sat orphaned.

### 5.1 `r3` PC-1 verification, `ModData` NRE, Tyler Bass crash (`0xC0000005`), and 5-divergence plugin alignment (2026-11-28)

Rebuilding `Mu_Buf12v2` from a fresh `.fbproject` after the `OldRootGuid` fix produced **`Mu_Buf12v2_b3487916_r3.fbmod`**
(67,302,323 B, sha256 `4410546cbd21a75c8baa894d59e759d942f300abf66df0f2cf29279f0cb56137`, v`1.1-b3487916`, 12/12 built,
`pointers_rewritten` 8–38, 1,267 resources, 0 unencrypted) with saved L3 SBD proof in
`data/mod_builds/buf_12_v2_b3487916_r3/sbd_proof/sbd_verify.json` + `shaderblockdepot_33619955386171382695.res.bin`
(2,709 B, sha256 `9253b364…`): `basstyler_21170_color` `FileGuid` and `RootGuid` each appear 1× (LE) in the SBD,
`anzalonealex_12613_color` appears 0×, and `object_mesh_matches_basstyler_mesh: true`.

Running `r3` on PC-1 exposed two critical findings:

1. **Stale `ModData\Mu Faces` triggers the 2026-11-18 Mod Manager apply-time NRE:** Launching `r3` over the existing `ModData\Mu Faces`
   tree hit the 1,150-byte `FrostyModExecutor.Run` `NullReferenceException`
   (`data/mod_builds/buf_12_v2_b3487916_r3/crashlog_20261128_202743.txt`, a **Mod Manager apply-time** error, not the
   in-game crash) despite 0 header/chunk/bundle diffs vs `r2`. Deleting `ModData\Mu Faces` cleared it completely:
   `\Mu Madden Launch Mu Faces` applied cleanly in **4.92 min**
   (`applied_mods.json` 18/18 ending `Mu_Buf12v2_b3487916_r3.fbmod` v`1.1-b3487916`).
2. **In-game no-head render + `0xC0000005` crash on Tyler Bass (`152`):** On `CAREER-TUNE-FC06`, entering
   `EDIT PLAYER` → `APPEARANCE` on Tyler Bass (`152`) rendered **no head**
   (`data/pilot_runs/2026-11-28_2151_capture_buf12_v2_r3/steps/0050_PLAYER_EDIT_APPEARANCE.png`) and crashed Madden
   with a null-pointer read at offset `0x20` (`0xC0000005`, `Madden27.exe+0x556ac99`; 3 minidumps saved in
   `data/mod_builds/buf_12_v2_b3487916_r3/crash_dumps/`). Without symbols, the exact fault site inside `Madden27.exe`
   cannot yet be tied definitively to BRT, mesh, or shader code (**suspected**, not proven).

**Five divergences found via `dnfile` IL dump of `DuplicationPlugin.dll::DuplicatePlayerFaceMenuExtension`:** `MmcHarness.cs::FaceDuplicate`
had five divergences from MMC Editor's own *Duplicate Player Face* plugin:

1. **Missing `unwantedTypes` + `rootcolor`/`tipcolor` filter:** The plugin skips 9 EBX types
   (`BundleRefTableBlueprint`, `BundleRefTableBlueprintBundle`, `StrandHairBindAsset`, `StrandHairAsset`,
   `AppearanceShaderPreset`, `AppearanceShaderExpressionPreset`, `ShaderExpressionPreset`, `StrandHairColliderSetAsset`,
   `GpuDeformBaseMeshAsset`) and any entry whose `DisplayName`/leaf contains `rootcolor` or `tipcolor`. Previously
   `MmcHarness.cs` duplicated all EBX per player — creating **7–23 `*_brt` bundles per player** (8 on Bass; 201
   `BundleRefTableBlueprintBundle` and 165 `BundleRefTableBlueprint` duplicates across the cohort; nothing proves
   those bundles were empty), adding 21 entries (including `_mesh` and `*_brt`) to `playerhead_brt`, and rewriting
   `basstyler_21170_playerhead_brt.Blueprint → basstyler_21170`.
2. **Fallback `DuplicateRes` loop:** The plugin never calls `DuplicateRes` on extra folder resources
   (`ShaderStateAssetId`, etc.); only per-type extensions duplicate their owned `MeshSet`/`Texture`/`ShaderBlockDepot`
   resources + chunks.
3. **`DuplicationTool.DuplicateAsset`/`AddToBRT` instead of direct extension dispatch + scoped BRT:** The plugin loads
   `MeshVariationDb.LoadVariations()` if `!IsLoaded`, dispatches directly to the matching `DuplicateAssetExtension`
   subclass via `TypeLibrary.IsSubClassOf` (`extension.DuplicateAsset(entry, target, false, null)`), adds ONLY
   `ObjectBlueprint` and `TextureAsset` entries to `playerhead_brt` via `BundleRefTableResourceV2.DupeAsset`, and calls
   `AssetManager.ModifyRes(brtEntry.ResRid, head_brt)` once after the loop.
4. **Over-broad reference rewrites:** The plugin rewrites external pointers ONLY on `ObjectBlueprint` and
   `MeshVariationDatabase` (never `BundleRefTableBlueprintBundle`, `TextureAsset`, or `SkinnedMeshAsset`), scoped to
   `Object.Internal.Mesh` and `Entries[0]` (`.Mesh`, `.Materials[].Material`, `.Materials[].MaterialVariation.Internal.Shader.TextureParameters[].Value`).
5. **Unfiltered `UpdateSBDTextures`:** The plugin passes ONLY duplicated `SkinnedMeshAsset` entries (and only falls
   through to `UpdateSBDTextures` on `MeshVariationDatabase` / non-`ObjectBlueprint` entries). Because every shipped
   head has at least one MVDB, that path always runs, so the harness's unconditional call is **behaviourally
   identical** rather than a deviation (`N1`, audit-c1 `M-2881`).

### 5.2 `r4` Bass smoke, the suspected subtree `MeshVariationDb_Win32` cause, JR's `M-2871` decisions, and the `r5` PASS (2026-11-29)

Testing the initial `r3` plugin alignment in a single-player Bass smoke (`Mu_Buf12v2_b3487916_r4_bass.fbmod`,
`data/mod_builds/buf_12_v2_b3487916_r4_bass/duplicate_bass_raw.json`: `skipped_unwanted_count: 17`, `brt_added_count: 4`,
`pointers_rewritten: 2`, `strings_rewritten: 0`, `sbd_updated: true`, zero BRT/preset types in `resources`)
**reproduced the same `0x14556ac99` crash** with an empty `0090_PLAYER_EDIT.png` (`crash_dumps/`). That exposed a strong
suspect for the `r4` crash — **suspected, not proven, until `r5` showed a head**:

- **Subtree `MeshVariationDb_Win32` assets skipped by `IsChild` (suspected `r4` cause):** `DuplicatePlayerFaceMenuExtension`
  collects assets with `StartsWith(origBasePath)` (the full subtree), whereas `MmcHarness.cs::IsChild` checked
  `name.IndexOf('/', folder.Length + 1) < 0` (direct children only). Under `anzalonealex_12613/`, both
  `anzalonealex_12613_playerhead_brt/MeshVariationDb_Win32` and
  `anzalonealex_12613_haircap_playerhead_brt/MeshVariationDb_Win32` live in **subfolders**, so `IsChild` skipped them
  completely (leaving `MeshVariationDatabase` duplicates and their `Mesh`/`Material`/`TextureParameters` rewrites absent
  from the mod). `FaceDuplicate` now uses `IsUnder` (`StartsWith(folder + "/", StringComparison.OrdinalIgnoreCase)`) in
  `Scan`, `EbxChildren`, and `ResChildren`, and `Suffix` normalizes nested subpaths (`_playerhead_brt/meshvariationdb_win32`,
  replacing any case-insensitive `prefix`/`baseName` with `newBase`).

**`r5` single-player Tyler Bass (`152`) smoke at `f61870dd` — PASS (`M-2885`, 2026-11-29):** the rebuilt harness
(scratch compile of `f61870dd`, no crash) made `Mu_Buf12v2_b3487916_r5_bass.fbmod` (`5,472,654` B, 22/22 encrypted
payloads, both nested `meshvariationdb_win32` EBX present). Launched on `CAREER-TUNE-FC06` through pack `Mu Faces` with
stale `ModData\Mu Faces` deleted, `EDIT PLAYER` → `APPEARANCE` on Bass rendered the painted `BassTyler_21170` face
cleanly with **zero crash** (contrast `r3`/`r4`'s `0x14556ac99`), and `facescan_build check` scored ArcFace
`head_to_headshot` **`0.2789`** — up from `r2`'s `0.0228` and `+0.0175` above Bass's own Blender `r2` render (`0.2614`),
though still under Tier T's `0.32` floor because Bass's Blender render itself is `0.2614`. That PASS is the evidence
that the subtree miss was the cause; the symbol-less `0x556ac99` crash address itself stays **unexplained** (no symbols),
so the mechanism is recorded as confirmed by the `r5` smoke, not by the fault address.

**JR's `M-2871` audit cleanup decisions (2026-11-29, implementing `audit-c1` Q1–Q3):**

- **`B1` (`M1`):** Keep calling `UpdateSbd` unconditionally once whenever `SkinnedMeshAsset` entries were duplicated.
  This is **behaviourally identical** to `DuplicatePlayerFaceMenuExtension` (`N1`, audit-c1 `M-2881`): the plugin reaches
  `UpdateSBDTextures` once per `MeshVariationDatabase` in the folder, every shipped head has at least one MVDB (all
  1,059 heads checked), and running it more than once rewrites the same bindings, so it is not a deviation.
- **`B2` (`L1`):** Replace `StringReferences` reflection/substring walking with field-scoped `FacePointerRewriter`
  matching the plugin IL (`ObjectBlueprint.Object.Internal.Mesh`, `MeshVariationDatabase.Entries[0].Mesh`,
  `Materials[].Material` preserving unmapped `ClassGuid` / mapping `OldRootGuid`/`ExportedSubobjects`, and
  `MaterialVariation.Internal.Shader.TextureParameters[].Value`) with **zero** substring string rewrites (`strings_rewritten`
  stays `0`).
- **`B3` (`L2.5`):** Emit `brt_head_added` (true ONLY when `DupeAsset` succeeds for the head `ObjectBlueprint`
  `dest + "/" + newBase`) and require `brt_head_added is True` in `tools/facescan_build.py::_validate_duplicate` (and
  preserve `brt_head_added`, `brt_added_count`, `skipped_unwanted_count` in `manifest.py`).
- **Intentional `L2.2`–`L2.4` choices documented in `tools/mmc_harness/README.md`:** `M-1838` accessory prefix renaming
  with preserved direct-child suffix casing (`L2.2` — a deliberate deviation from the plugin, which keeps an
  accessory's old name), `ModifyRes` only when `brt_added_count > 0` (`L2.3`), and V2→V1 BRT load fallback (`L2.4`).
  `IsUnder`'s `folder + "/"` is likewise a **deliberate stricter deviation** from the plugin's bare
  `StartsWith(origBasePath)` (`N2`, audit-c1 `M-2881`): no effect across the game, since 0 prefix siblings exist among
  the 1,059 head folders. Note `MeshVariationDb.LoadVariations` reads
  `<BaseDirectory>\Caches\<ProfileVersion>_mvdb.cache`, so keep `MuHarness\Caches\madden27_mvdb.cache` in sync with
  `MMC_Editor\Caches\madden27_mvdb.cache` (the default `MuHarness\bin\MmcHarness.exe` reaches it through the
  `MuHarness\bin\Caches` directory junction to `MuHarness\Caches`).

**Post-`r5` cleanup (`M-2891`, 2026-11-29):** `audit-c1`'s `M-2881` findings are closed. `L2`: the rewritten MVDB is
`Entries[0]` only (the plugin's own read, IL_075a-112d) and an unmapped `Entries[0].Mesh` now **throws** instead of
being skipped — matching the plugin, which indexes its old-to-new map with that `FileGuid` and throws on a miss.
`L3`: the saved `r4` artefact test is relabelled as a historical pre-fix record and an `r5` artefact test asserts the
table in `data/audit_reports/audit-c1/facescan-isunder-f61870d/report.md` (14 resources, 8 pointers / 4 non-root,
`brt_head_added`, 17 skipped, both nested MVDB names). `N1`–`N3`: `B1` documented as parity, `IsUnder` labelled a
deliberate stricter deviation, and the unused `srcRes` scan output removed.

---

## 6. Ranked hypotheses and the single test that separates them

| # | Hypothesis | Discriminating test | Cost |
|---|---|---|---|
| **H1** | **PROVEN (`references_rewritten: 0`, now fixed offline):** the duplicated `ObjectBlueprint` pointed `.Object.Mesh` at the donor mesh, which bound the donor texture (while `UpdateSbd` and `AddToBRT` succeeded) | **T2** (`t2_diag/before/` proved `0`; `t2_diag/after/` proved `pointers_rewritten: 10` and `.Object.Mesh` → `basstyler_21170_mesh`; rebuild + PC capture next) | Done offline; rebuild + PC capture next |
| **H2** | **DISPROVEN (`Mu Base` control):** `PLYR_ASSETNAME` already resolves to the duplicate (`152, 66, 518` drop to `gen_*` under `Mu Base` and switch to the donor mesh under `Mu Faces`) | **T3** (only needed if rebuilding after `:3277` fix still leaves a fallback) | 25 min, PC |
| **H3** | **CONFIRMED by the `r5` smoke (was SUSPECTED):** `r3` duplicated 7–23 `*_brt` bundles per player (8 on Bass) and polluted `playerhead_brt`; removing those in the `r4` Bass smoke still hit `0xC0000005` at `Madden27.exe+0x556ac99` (reading `0x20`, empty `0090_PLAYER_EDIT.png`), revealing `IsChild` had skipped both subfolder `MeshVariationDb_Win32` EBX assets. `r5` at `f61870dd` (subtree collection + `B1`–`B3`) rendered the painted face with **zero crash** (`M-2885`), so the subtree miss was the cause; the symbol-less `0x556ac99` address itself stays unexplained (`L3` note) | Subtree collection (`IsUnder`) + `B1`–`B3` cleanup in `MmcHarness.cs` (§5.1–§5.2); `r5` Bass smoke on PC-1 | Done: `r5` PASS (`M-2885`) |
| **H4** | The crop/scoring changes the number | **T5**: `NECK_OVERSHOOT_MAX_SHARE = 0.04` re-scored `buf_12_v2/qa.csv` (Bishop `213` → `0.1055`, 8-player mean `0.0518`, 0/8); Doman/Durant/Bell crop fixes still open | `0.04` cap re-scored; Doman/Durant/Bell open |

H1 (`MmcHarness.cs:3277` `StringReferences` leaving `.Object.Mesh` on the donor) is proven by T2 + `Mu Base`; H2 is no longer supported after `Mu Base` proved `PLYR_ASSETNAME` resolves the head.

---

## 7. The playbook (cheapest first, each with a decision point)

All commands assume the repo root, `.venv`, and WSL. Export on PC runs:

```bash
export MU_PILOT_LOCAL=1
export MADDEN_SAVES_DIR="/mnt/c/Users/jrere/Documents/Madden NFL 27/saves"
export MU_MMC_HARNESS="/mnt/c/Madden27Modding/MuHarness/bin/MmcHarness.exe"   # default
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
     r"C:\Madden27Modding\MuCyberfaces\export_basstyler_color.png",
     "--project", proj], timeout=800)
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

**Measured 2026-11-28 (`builder-h4` before, `builder-h6` after; `data/facescan/cohorts/buf_12_v2/t2_diag/{before,after}/`, `anzalonealex_12613` → `BassTyler_21170`):**
- **Before (`t2_diag/before/`):** `brt_updated: true`, `sbd_updated: true` (no `sbd_note`), `references_rewritten: 0`, `resources_copied: 2`, `resource_count: 29`. `UpdateSBDTextures` **did** rewrite `basstyler_21170`'s `ShaderBlockDepot` to bind `basstyler_21170_color` (`0` donor `_color` GUIDs remain — **builder-h4 run, not saved; save SBD res/dump at cohort rebuild**), while `StringReferences.Changed` (`MmcHarness.cs:3277`) rewrote **0** `PointerRef`s because it compared against the newly duplicated asset's `RootInstanceGuid`, leaving `basstyler_21170` `.Object.Mesh` on `anzalonealex_12613_mesh`.
- **After (`t2_diag/after/`):** with `StringReferences` comparing against the source asset's `OldRootGuid` (and `pointers_rewritten` emitted separately), T2 returned `brt_updated: true`, `sbd_updated: true`, `references_rewritten: 10`, **`pointers_rewritten: 10`**, `strings_rewritten: 0`, `modify_ebx_count: 10`, `raw_riff_count: 0`, `ebx-dump` proved `basstyler_21170` `.Object.Mesh` → `basstyler_21170_mesh`, and throwaway `.fbmod` export (`4,924,613` B, 53 records) succeeded.

`brt_updated` has a known **false-positive**: it reports `IsModified` after duplication, so a project that already
had a modified table reports true even when this face was not added (`data/commit_audits/2026-11-13_…a7226fb..00fdbd5.md:66`).
Use a fresh project for T2.

### T3 — is the resolving field `PLYR_ASSETNAME` or `GenericHeadAssetName`? (PC, ~25 min)

The clone already exists and already carries every asset name (`CAREER-TUNE-FC05`, and `PLYR_ASSETNAME =
BassTyler_21170` on Bass). Write **`GenericHeadAssetName`** for one player on a fresh clone of `CAREER-TUNE-FC05` and
compare the frame with the same player under `PLYR_ASSETNAME` alone (which the 2026-11-28 run already captured):

```bash
# 1. one clone, one player, one field — on a COPY of CAREER-TUNE-FC05, never CAREER-MU*
python3 -m tools.madden_pilot clone-save --from CAREER-TUNE-FC05 --to CAREER-TUNE-H2A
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

### 9.1 `_validate_duplicate` and `FacePointerRewriter` (`pointers_rewritten` & `brt_head_added` gates)

Previously, `_validate_duplicate` (`tools/facescan_build.py:247`) discarded `brt_updated`, `sbd_updated`, `sbd_note`,
and `references_rewritten`. `_validate_duplicate` + `headshots/facescan/manifest.py` now preserve those fields plus
`pointers_rewritten`, `strings_rewritten`, `brt_head_added`, `brt_added_count`, and `skipped_unwanted_count` in
`manifest.json` (`duplicate`) and enforce `brt_updated: true`, `brt_head_added is True`, `sbd_updated: true` (no
`sbd_note`), `references_rewritten > 0`, and **`pointers_rewritten > 0`** whenever built. That gate is a **deliberate
build-time guard against `0`-pointer or head-BRT-missing duplicates** — rejecting stale harnesses omitting
`pointers_rewritten` or `brt_head_added`, string-only rewrites, or faces whose head `ObjectBlueprint` failed `DupeAsset`.
`FacePointerRewriter` performs field-scoped `ObjectBlueprint` and `MeshVariationDatabase` pointer rewrites only, with
`strings_rewritten: 0`. **Fresh project on retry:** because `duplicate-face` saves the duplicated entries into `<project>`
before `_validate_duplicate` runs, a failed gate leaves the destination folder inside that `.fbproject`; always retry
into a **fresh** `.fbproject` path. (Also note Audit-16 F2-1/F2-2 on chunk reporting and filtering `UpdateSbd` to `_mesh` entries only.)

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
- **the neck allowance is capped (`NECK_OVERSHOOT_MAX_SHARE = 0.04`)**: Bass's real `152.png` blob was `+0.0022·H`
  past `0.62·H`, while an uncapped `NECK_TOP_MAX_SHARE`/`NECK_HEIGHT_MAX_SHARE` admitted Bishop's `423×294` shoulder
  blob (`213.png`, `+0.1022·H`). Capping the overshoot at `0.04·H` keeps Bass while restoring Bishop's `224×279` head
  blob (`tests/test_facescan_check_crop.py`).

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
| harness wrapper | `tools/mod_builder/harness.py` (`MU_MMC_HARNESS`, default `/mnt/c/Madden27Modding/MuHarness/bin/MmcHarness.exe`) |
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

| player_id | pgid | player | asset | donor base | tone | Blender | in-game (v1 / `buf_12_v2`) |
|---|---|---|---|---|---|---|---|
| 152 | 21170 | Tyler Bass | `BassTyler_21170` | `anzalonealex_12613` | 1 | 0.2614 | 0.0341 / 0.0228 |
| 974 | 15316 | Jordan Hancock | `HancockJordan_15316` | `baileyjake_20480` | 2 | 0.3005 | 0.1048 / 0.1034 |
| 213 | 14958 | Cole Bishop | `BishopCole_14958` | `baileyjake_20480` | 2 | 0.4150 | 0.0656 / 0.1055 |
| 66 | 1317 | Joe Andreessen | `AndreessenJoe_1317` | `bostondenzel_1833` | 3 | 0.2971 | 0.0258 / 0.0286 |
| 190 | 22487 | Christian Benford | `BenfordChristian_22487` | `bostondenzel_1833` | 3 | 0.3872 | 0.0673 / 0.0996 |
| 1199 | 15174 | Landon Jackson | `JacksonLandon_15174` | `allgeiertyler_22315` | 4 | 0.3552 | 0.0863 / 0.0757 |
| 461 | 1130 | Travis Clayton | `ClaytonTravis_1130` | `bynumcamryn_21447` | 5 | 0.3303 | −0.0758 / −0.0390 |
| 1454 | 4785 | Keleki Latu | `LatuKeleki_4785` | `bynumcamryn_21447` | 5 | 0.2755 | practice squad |
| 518 | 13177 | Austin Corbett | `CorbettAustin_13177` | `brownderrick_21286` | 6 | 0.3962 | 0.0393 / 0.0176 |
| 184 | 1853 | Skyler Bell | `BellSkyler_1853` | `tatecarnell_16186` | 6 | 0.4147 | crop (`no_face_detected`) |
| 644 | 16177 | Tommy Doman Jr | `DomanJrTommy_16177` | `addisonjordan_22693` | 7 | 0.2774 | crop (`crop_refused`) |
| 676 | 16219 | Zane Durant | `DurantZane_16219` | `addisonjordan_22693` | 7 | 0.1266 | crop (`crop_refused`) |

**Build facts:** `Mu_Buf12v2_b3487916.fbmod`, title *Mu Cyberfaces buf_12 v2*, version `1.0-b3487916`,
**67,299,600 B**, sha256 `619124ac…4e82`, **955 payloads**, built 12/12 with 0 failed from the current projection
painter at `d8235de1`; project `buf_12_v2_b3487916.fbproject` (98 MB). The v1 build
(`Mu_Buf12_b3487916.fbmod`, 73,515,494 B, 1,071 payloads) carries the **old UV painter** and scores 0.0764 mean in
Blender — it is on disk, unnamed by any pack, and must never be the one applied.

**Players sharing a donor (`baileyjake_20480`, `bostondenzel_1833`, `bynumcamryn_21447`):** Hancock and Bishop show the
**same** `baileyjake_20480` donor hair and render in `in_game/974.png` and `213.png`, matching the `0.3715–0.7070`
v2-donor cosines across all 8 scored captures (pre-fix `references_rewritten: 0` left `.Object.Mesh` on the donor mesh;
now fixed and verified offline in `data/facescan/cohorts/buf_12_v2/t2_diag/after/`).
